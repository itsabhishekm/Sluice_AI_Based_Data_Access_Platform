import json

from sluice_ai_gateway import AgentCatalog, LLMGateway
from sluice_contracts.chat import PlannerOutput
from sluice_core.logs import get_logger
from sluice_guardrails import check_plan

log = get_logger("agents")

SYSTEM = ("You are the planner of a data access platform. Choose an action and the sub agents to run. "
          "Only use agents from the allowed list. Reply with JSON matching the PlannerOutput schema.")


def plan(gateway: LLMGateway, catalog: AgentCatalog, *, role: str, user_id: str | None, query_id: str,
         scope: str, question: str, view_id: str | None = None) -> PlannerOutput:
    allowed = catalog.allowed_agents(role)
    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": json.dumps({"role": role, "scope": scope, "allowed_agents": allowed,
                                                "question": question})},
    ]

    def must_be_allowed(p: PlannerOutput) -> None:
        if p.role != role:
            raise ValueError(f"role must be {role!r}")
        catalog.check_plan(role, p.sub_agents)   # a bad plan triggers the gateway's one retry

    result = gateway.generate("planner", messages, PlannerOutput, validate=must_be_allowed)
    out: PlannerOutput = result.parsed  # type: ignore[assignment]
    check_plan(catalog, role, out.sub_agents)    # final guard: raises 451 plan_not_allowed
    log.decision("planner chose an action", role=role, action=out.action, sub_agents=out.sub_agents, route_used=result.route)
    return out
