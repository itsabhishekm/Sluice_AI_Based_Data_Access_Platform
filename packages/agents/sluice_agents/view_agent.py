"""Create-API agent: a plain-language request becomes a ViewDefinition, which is validated before anything is built."""
import re
from collections.abc import Callable
from uuid import UUID

from sluice_ai_gateway import LLMGateway
from sluice_contracts.views import ProposedView, ViewDefinition
from sluice_view_builder import ColumnMeta, validate_definition

from ._call import call


def propose_view(gw: LLMGateway, request: str, cols: dict[UUID, ColumnMeta], granted: set[UUID], max_rows: int) -> ViewDefinition:
    catalog = [{"column_id": str(c.column_id), "table_id": str(c.table_id), "table": c.table_name, "name": c.name, "tier": c.tier}
               for c in cols.values() if c.table_id in granted]

    def valid(d: ViewDefinition) -> None:
        validate_definition(d, cols, granted, max_rows)      # a bad definition triggers the gateway's one retry with the reason
    return call(gw, "sql", "Propose a view definition using only the listed columns. Tier 2 and 3 columns need a justification.",
                {"request": request, "columns": catalog, "max_rows": max_rows}, ViewDefinition, validate=lambda d: _wrap(valid, d))


# A cheap first check so ordinary data questions never pay for an extra planner call. The planner still makes the decision.
_VIEW_WORDS = re.compile(r"\b(create|make|build|set\s*up|save|add)\b.*\b(view|api|endpoint)s?\b", re.I | re.S)
_HOW_TO = re.compile(r"\bhow\s+(do|can|would|should)\s+(i|we)\b|\bhow\s+to\b|\bwhat\s+(is|are)\b", re.I)


def wants_view(question: str) -> bool:
    """True when the message reads like a request to create a view, so the planner is asked to route it."""
    return bool(_VIEW_WORDS.search(question)) and not _HOW_TO.search(question)


def propose_named_view(gw: LLMGateway, request: str, cols: dict[UUID, ColumnMeta], granted: set[UUID], max_rows: int) -> ProposedView:
    """The view agent for the assistant chat: a definition plus the name the researcher asked for.
    Only tier 1 columns are offered. A tier 2 or 3 column needs a justification the researcher writes themselves, in the Views tab."""
    open_cols = {k: c for k, c in cols.items() if c.tier == 1}
    catalog = [{"column_id": str(c.column_id), "table_id": str(c.table_id), "table": c.table_name, "name": c.name}
               for c in open_cols.values() if c.table_id in granted]

    def valid(p: ProposedView) -> None:
        if p.missing:
            return                                           # the route refuses it; no point retrying
        validate_definition(p.definition, open_cols, granted, max_rows)
    return call(gw, "sql", "Turn the request into a view: a name and a view definition using only the listed columns. Use the name the user gave "
                "exactly; if none, use a short snake_case name. Match the user's words to column and table names (for example 'host type' is host_type). "
                "List in missing every table or column the user asked for that is not in the list, and never swap in a different column. "
                "Use the max_rows given as row_limit unless the user asked for fewer.",
                {"request": request, "columns": catalog, "max_rows": max_rows}, ProposedView, validate=lambda p: _wrap(valid, p))


def _wrap(fn: Callable, d):
    from sluice_core.errors import SluiceError
    try:
        fn(d)
    except SluiceError as e:
        raise ValueError(f"{e.code}: {e.message}") from e
