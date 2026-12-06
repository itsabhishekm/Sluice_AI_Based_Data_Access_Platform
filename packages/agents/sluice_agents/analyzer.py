"""Analyzer: question -> subqueries -> judge -> SQL -> filter -> run -> answer.

The loop runs at most MAX_ROUNDS times. If the judge never approves, the user gets a loop_failed answer and no SQL runs.
SQL only runs after the filter passes, and `execute` is injected so this package never touches a database."""
import uuid
from collections.abc import Callable

from sluice_ai_gateway import LLMGateway
from sluice_contracts.chat import GeneratorOutput, JudgeVerdict, SqlOutput, SubAgentOutput
from sluice_core.errors import SluiceError
from sluice_core.logs import get_logger
from sluice_sql_firewall import Allowed, check_sql

from ._call import call
from .sql_rules import SQL_RULES

log = get_logger("agents")
MAX_ROUNDS = 3
MAX_SUBQUERIES = 4
PLANNER_RULES = (
    "You break a data question into subqueries over the given tables only. Use as few subqueries as you can, at most 4: a subquery may return several aggregates at once "
    "(for example the row count and the distinct count of a column in one query), so do not give each measure its own subquery. "
    "For a broad question such as 'describe my data', plan at most 3 subqueries per table: its row count; the distinct values or counts of its main category columns; "
    "and the min and max of its year or date columns. For a question about one column, plan: its distinct values with a count for each, the number of empty (NULL) values, "
    "and its min and max when it is ordered. Every subquery must be answerable with one simple SELECT of aggregates over one table, with no joins to computed tables."
)
FAILED = "I could not turn that into a query I can check against your grants. Try naming the table and the measure you want."
NO_PLAN = "I couldn't work out a query for that. Try asking about a specific measure, or use the Views tab to build a view."
INVALID_TWICE = "the model returned invalid output twice"     # the gateway's message when a reply fails validation twice (not an outage)


class Analyzer:
    def __init__(self, gateway: LLMGateway, allowed: Allowed, execute: Callable[[str], list[dict]], max_rows: int):
        self.gw, self.allowed, self.execute, self.max_rows = gateway, allowed, execute, max_rows

    def _ids(self, user_id: str, qid: str):
        return dict(schema_version="v1", user_id=user_id, query_id=qid, role="researcher", scope="sample", view_id=None)

    def ask(self, user_id: str, question: str) -> GeneratorOutput:
        qid = uuid.uuid4().hex
        log.step("analyzer started", query=qid[:8], user=user_id[:8], tables=len(self.allowed.tables))
        ids = self._ids(user_id, qid)
        schema = {t: sorted(c) for t, c in self.allowed.tables.items()}
        feedback = None
        plan = verdict = None
        for rnd in range(1, MAX_ROUNDS + 1):
            try:
                plan = call(self.gw, "planner", PLANNER_RULES,
                            {"question": question, "tables": schema, "round": rnd, "judge_feedback": feedback}, SubAgentOutput,
                            validate=self._few_subqueries)
            except SluiceError as e:
                # A plan that is invalid twice means the question has no query in it, not that the service is down: answer in words.
                if e.code == "upstream_unavailable" and e.message == INVALID_TWICE:
                    log.decision("analyzer gave up: the planner could not produce a valid plan, so no SQL runs", round=rnd, query=qid[:8],
                                 reason=(e.detail or {}).get("reason"))
                    return self._answer(ids, NO_PLAN)
                raise
            verdict = call(self.gw, "guardrail", "You judge whether each subquery is grounded in the tables, correct and not a near copy of a past one.",
                           {"question": question, "tables": schema, "subqueries": [s.model_dump() for s in plan.subqueries]}, JudgeVerdict,
                           validate=lambda v, p=plan: self._verdicts_match(v, p))
            log.tool("judge", "plan judged", round=rnd, subqueries=len(plan.subqueries), approved=verdict.approved)
            if verdict.approved:
                break
            feedback = [v.requested_change for v in verdict.verdicts if not v.approved and v.requested_change]
        if not (verdict and verdict.approved and plan):
            log.decision("analyzer gave up: the judge never approved the plan, so no SQL runs", rounds=MAX_ROUNDS, query=qid[:8])
            return self._answer(ids, FAILED)
        results, not_answered = {}, []
        for sq in plan.subqueries:
            try:
                out = call(self.gw, "sql", "Write one read-only PostgreSQL SELECT for this subquery using only the given tables and columns. " + SQL_RULES,
                           {"subquery": sq.text, "tables": schema}, SqlOutput,
                           validate=lambda o: check_sql(o.sql, self.allowed, self.max_rows) and None)
            except SluiceError as e:
                # Twice-blocked SQL is the model's mistake, not an outage: say so plainly instead of "service unavailable".
                if e.code == "upstream_unavailable" and "blocked_by_guardrail" in str((e.detail or {}).get("reason", "")):
                    log.decision("one subquery skipped: the model's SQL was blocked by the filter twice; the others still run", subquery=sq.subquery_id,
                                 reason=(e.detail or {}).get("reason"))
                    not_answered.append(sq.text)
                    continue
                raise
            checked = check_sql(out.sql, self.allowed, self.max_rows)   # the filter is final, whatever the model said
            log.tool("sql_filter", "model SQL passed the filter and will run", subquery=sq.subquery_id, tables=checked.tables)
            results[sq.subquery_id] = {"sql": checked.sql, "rows": self.execute(checked.sql)}
        if not results:
            return self._answer(ids, FAILED)
        text = call(self.gw, "answer", "Explain the results to the researcher in plain words. Use only the rows given. If not_answered lists parts of the question "
                    "that could not be turned into a query, say briefly which parts were not answered and suggest asking about them separately. "
                    "Say exactly what was checked: if empty (NULL) values were not counted, do not say there are none missing. When the question asks to analyse or describe a column, "
                    "give the distinct values or range, each value's share of the rows as a percentage, and the change from one value to the next when the values are ordered, "
                    "and remind the reader that these are counts of records. Only use tables and columns that appear in the results. "
                    "Write a table as markdown with a header row, a separator row and one row per line, and put every bullet on its own line.",
                    {"question": question, "results": results, "not_answered": not_answered}, GeneratorOutput)
        log.step("analyzer answered", query=qid[:8], statements=len(results))
        return text

    @staticmethod
    def _few_subqueries(p: SubAgentOutput) -> None:
        if not 1 <= len(p.subqueries) <= MAX_SUBQUERIES:
            raise ValueError(f"plan between 1 and {MAX_SUBQUERIES} subqueries; combine related measures into one subquery")

    @staticmethod
    def _verdicts_match(v: JudgeVerdict, p: SubAgentOutput) -> None:
        want, got = {s.subquery_id for s in p.subqueries}, {x.subquery_id for x in v.verdicts}
        if want != got:
            raise ValueError("verdicts must cover exactly the subqueries")
        if v.approved != all(x.approved for x in v.verdicts):
            raise ValueError("approved must be true only if every subquery is approved")

    def _answer(self, ids, message):
        return GeneratorOutput(**ids, message=message, follow_up_question=None, needs_confirmation=False, source_query_ids=[], sources=[])


__all__ = ["Analyzer", "FAILED", "MAX_ROUNDS", "NO_PLAN", "SluiceError"]
