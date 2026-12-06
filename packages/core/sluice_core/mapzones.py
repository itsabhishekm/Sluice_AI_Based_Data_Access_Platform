"""Pure rules for a knowledge map: which zone a topic is in, and which activities an approval allows. No database, no model."""
from uuid import UUID


def zones_for(onto: list[dict], core_ids: set[UUID], similar_ids: set[UUID] | None = None) -> dict[UUID, str]:
    """topic_id -> 'core' | 'adjacent' for every topic that is not outside. `similar_ids` are topics whose embedding similarity to a
    core topic reached t_adj (decided by the caller, who owns the embeddings)."""
    by_id = {t["topic_id"]: t for t in onto}
    children: dict[UUID | None, list[UUID]] = {}
    for t in onto:
        children.setdefault(t["parent_id"], []).append(t["topic_id"])
    core, stack = set(), [c for c in core_ids if c in by_id]
    while stack:
        n = stack.pop()
        if n not in core:
            core.add(n)
            stack.extend(children.get(n, []))
    adjacent: set[UUID] = set()
    for c in core:
        parent = by_id[c]["parent_id"]
        if parent in by_id:
            adjacent.add(parent)
            adjacent.update(children.get(parent, []))        # siblings
    adjacent.update(i for i in (similar_ids or set()) if i in by_id)
    out = {t: "adjacent" for t in adjacent - core}
    out.update({t: "core" for t in core})
    return out


def activities_for(outputs: list[str]) -> list[str]:
    return ["explore", *[{"aggregates": "aggregate", "row_level": "row_level", "export": "export"}[o] for o in outputs if o in ("aggregates", "row_level", "export")]]
