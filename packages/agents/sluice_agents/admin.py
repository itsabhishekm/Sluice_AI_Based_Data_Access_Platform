"""Read-only admin assistant: a question becomes one SELECT over the ticket view only, through the same SQL filter."""
from collections.abc import Callable

from pydantic import BaseModel
from sluice_ai_gateway import LLMGateway
from sluice_contracts.chat import SqlOutput
from sluice_core.errors import SluiceError
from sluice_core.logs import get_logger
from sluice_sql_firewall import Allowed, check_sql, selects_literal_text

from ._call import call
from .sql_rules import SQL_RULES

log = get_logger("agents.admin")


class AdminSummary(BaseModel):
    summary: str


class SqlJudgement(BaseModel):
    approved: bool
    requested_change: str | None = None


class AnswerJudgement(BaseModel):
    grounded: bool
    problem: str | None = None


MAX_ROUNDS = 2

TICKET_VIEW = Allowed({"v_tickets": frozenset({"ticket_type", "ref_id", "user_id", "user_name", "status", "level", "opened_at", "closed_at", "reason", "outcome"})})

NOTES = ("ref_id and user_id are UUIDs. The screens show only the first four hex characters of ref_id, with a letter in front (R- for access requests, F- for drift, C- for collusion), "
         "so match a short id such as 'E0B8' or 'F-E0B8' with ref_id::text ILIKE 'e0b8%', never with ref_id = 'E0B8'. "
         "When the admin says open, or needing review, they mean not closed: use status <> 'closed', not status = 'open' (flags under review have status in_review). "
         "user_name is the person's full name: for a question about who or which user, select user_name (not ref_id). reason is the explanation text of a drift or collusion flag; "
         "for an access request it summarises the current risk report and what was requested; it is empty for appeals, so for those say that no reason is recorded. For a why or summarise question, select ticket_type, ref_id, status, level, user_name and reason, "
         "and put the reason in the answer. Never invent a reason or any other value with a literal text value. "
         "outcome is what was decided once a ticket is finished: for access it is approved, declined or expired (so 'approved requests' means ticket_type = 'access' AND outcome = 'approved'; "
         "'declined' and 'expired' work the same way); for a drift or collusion flag it is the admin's verdict; for an appeal it is upheld or overturned; it is empty while the ticket is open. "
         "Never treat status = 'closed' as approved. Match a person by name with user_name ILIKE '%hana%hopeful%' (case and spacing may differ), never with a long exact string. "
         "'Opened for' a person means their tickets with status <> 'closed' unless the admin says ever or in total; 'other tickets' means every ticket_type for that person. "
         "The admin uses 'request', 'ticket' and 'flag' loosely. Add a ticket_type filter only when they name the kind: 'access request' means access, 'drift flag' means drift, 'collusion flag' means collusion, "
         "'appeal' means appeal. A bare 'request', 'ticket' or 'flag' (for example 'which open requests are High') means every ticket_type, so do not filter on ticket_type; select ticket_type so the answer can say which kind each one is. "
         "ticket_type is exactly one of: access, drift, collusion, appeal. status is one of: open, monitoring, in_review, awaiting_user, closed. level is mild, medium or high.")


def _no_literals(sql: str) -> None:
    if selects_literal_text(sql):
        raise SluiceError("bad_request", "do not select a made-up text value as a column; select only the view's own columns (a text value is fine inside WHERE)")


def ask_admin(gw: LLMGateway, question: str, execute: Callable[[str], list[dict]], max_rows: int = 200) -> dict:
    """Question -> SELECT -> judge approves the SELECT -> rows -> answer -> judge checks the answer against the rows."""
    view = {"v_tickets": sorted(TICKET_VIEW.tables["v_tickets"])}
    feedback, checked = None, None
    for rnd in range(1, MAX_ROUNDS + 1):
        out = call(gw, "sql", "Write one read-only SELECT over v_tickets to answer the admin's question. " + SQL_RULES,
                   {"question": question, "view": view, "notes": NOTES, "judge_feedback": feedback}, SqlOutput,
                   validate=lambda o: _no_literals(o.sql) or check_sql(o.sql, TICKET_VIEW, max_rows) and None)
        cand = check_sql(out.sql, TICKET_VIEW, max_rows)   # the filter is final, whatever the model said
        j = call(gw, "guardrail", "You judge whether this SELECT answers the admin's question using only the given view, with the right filters and value spellings. Reject it if it adds a column holding made-up literal text, or if it treats open as status = 'open' when the admin means not closed. Approve only if it is right.",
                 {"question": question, "view": view, "notes": NOTES, "sql": cand.sql}, SqlJudgement)
        log.tool("judge", "admin query judged", round=rnd, approved=j.approved, change=j.requested_change or "none")
        if j.approved:
            checked = cand
            break
        feedback = j.requested_change or "The query does not answer the question."
    if checked is None:
        log.decision("admin assistant gave up: the judge never approved a query, so nothing ran", rounds=MAX_ROUNDS)
        raise SluiceError("bad_request", "The assistant could not write a query it was confident in. Try rephrasing, for example by naming the ticket type.")
    rows = execute(checked.sql)
    return {"sql": checked.sql, "rows": rows, "summary": summarise(gw, question, rows, checked.sql)}


def _plain(rows: list[dict]) -> str:
    if not rows:
        return "Nothing matched that question."
    return f"{len(rows)} record{'s' if len(rows) != 1 else ''} matched. The details are in the table."


SUMMARY_RULES = ("Answer the admin's question using only these rows, in up to five plain sentences; when several tickets matched, use one short bullet per ticket instead. "
                 "Do not mention SQL, tables or columns by their database names. Name a ticket by its short_id value and say how many matched. "
                 "When a row has a reason, explain it in plain words: for an access request it summarises the risk report (risk index, scores, suggested action, "
                 "missing items, what was requested); for a drift or collusion flag it is the explanation of the flag. Say that no reason is recorded only when "
                 "the reason is empty. Open means not closed: a ticket whose status is open, monitoring, in_review or awaiting_user is open, so describe it with "
                 "its own status (for example 'in review') and never contradict the rows. If none matched, say so and state in plain words which filters were "
                 "applied (from filters_used).")


_PREFIX = {"access": "R", "drift": "F", "collusion": "C"}


def _with_short_ids(rows: list[dict]) -> list[dict]:
    """The screens show a ticket as R-/F-/C- plus the first four characters of its id. Put that label in the rows so the writer and the judge both see it."""
    out = []
    for r in rows:
        r = dict(r)
        if r.get("ref_id"):
            r["short_id"] = f"{_PREFIX.get(str(r.get('ticket_type')), 'T')}-{str(r['ref_id'])[:4].upper()}"
        out.append(r)
    return out


def summarise(gw: LLMGateway, question: str, rows: list[dict], sql: str = "") -> str:
    """Write the answer, have the judge check every claim against the rows, retry once with its objection. If it never passes, give the plain count."""
    shown = _with_short_ids(rows[:20])
    problem = None
    try:
        for rnd in range(1, MAX_ROUNDS + 1):
            out = call(gw, "answer", SUMMARY_RULES, {"question": question, "rows": shown, "total_rows": len(rows), "filters_used": sql, "judge_feedback": problem}, AdminSummary)
            j = call(gw, "guardrail", "You check an answer against the rows it was written from. It is grounded only if every number, status and id in it appears in the rows (a ticket's short_id is its label) and the count is right.",
                     {"question": question, "rows": shown, "total_rows": len(rows), "answer": out.summary}, AnswerJudgement)
            log.tool("judge", "admin answer judged", round=rnd, grounded=j.grounded, problem=j.problem or "none")
            if j.grounded and out.summary.strip():
                return out.summary.strip()
            problem = j.problem or "Some claim is not in the rows."
    except Exception as e:  # noqa: BLE001
        log.warn("answer step failed, using the plain count", error=str(e)[:160])
        return _plain(rows)
    log.decision("answer was never judged grounded, so the plain count is shown instead", rounds=MAX_ROUNDS)
    return _plain(rows)
