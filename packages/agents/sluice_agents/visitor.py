"""Visitor assistant: catalog metadata only. Guardrails run before and after the model, and the answer may only cite
sources that retrieval returned."""
import json
import uuid

from sluice_ai_gateway import AgentCatalog, LLMGateway
from sluice_contracts.chat import GeneratorOutput, PlannerOutput
from sluice_core.errors import SluiceError
from sluice_core.logs import get_logger
from sluice_guardrails import check_input, check_output, check_scope

from . import general
from .planner import plan
from .retrieval import KeywordCatalogSearch

log = get_logger("agents")
OUT_OF_SCOPE = general.OUT_OF_SCOPE
ANSWER_THRESHOLD = 0.5


class VisitorAssistant:
    def __init__(self, gateway: LLMGateway, catalog: AgentCatalog, search: KeywordCatalogSearch):
        self.gateway, self.catalog, self.search = gateway, catalog, search

    def ask(self, question: str) -> GeneratorOutput:
        check_input(question)
        check_scope(question, "visitor")
        chat = general.reply(self.gateway, "visitor", question)      # greetings and questions about the platform
        if chat is not None:
            check_output(chat.message, "visitor")
            return chat
        qid = uuid.uuid4().hex
        planned: PlannerOutput = plan(self.gateway, self.catalog, role="visitor", user_id=None, query_id=qid,
                                      scope="catalog", question=question)
        base = dict(schema_version="v1", user_id=None, query_id=qid, role="visitor", scope="catalog", view_id=None)
        if planned.action == "clarify":
            return GeneratorOutput(**base, message=planned.clarify_reason or "Can you say more about what you need?",
                                   follow_up_question=None, needs_confirmation=False, source_query_ids=[], sources=[])
        chunks, confidence = self.search.search(question)
        log.tool("catalog_search", "catalog entries retrieved", n=len(chunks), confidence=confidence)
        if confidence < ANSWER_THRESHOLD:
            log.decision("visitor question out of scope: retrieval confidence below the threshold", confidence=confidence, threshold=ANSWER_THRESHOLD)
            out = general.answer_or_decline(self.gateway, "visitor", question)     # a platform question the patterns missed still gets an answer
            check_output(out.message, "visitor")
            return out
        ids = {c.id for c in chunks}
        messages = [
            {"role": "system", "content": "Answer only from the catalog entries given. Never invent tables or values. "
                                          "Reply with JSON matching the GeneratorOutput schema."},
            {"role": "user", "content": json.dumps({"question": question,
                                                    "entries": [c.__dict__ for c in chunks]})},
        ]

        def grounded(o: GeneratorOutput) -> None:
            stray = [s.id for s in o.sources if s.id not in ids]
            if stray:
                raise ValueError(f"sources not in the retrieved entries: {stray}")

        out = self.gateway.generate("answer", messages, GeneratorOutput, validate=grounded).parsed
        assert isinstance(out, GeneratorOutput)
        try:
            check_output(out.message + " " + (out.follow_up_question or ""), "visitor")
            log.tool("guardrail", "visitor answer passed the output check", sources=len(out.sources))
        except SluiceError:
            log.decision("visitor answer withheld by the output guardrail")
            raise
        return out
