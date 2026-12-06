from dataclasses import dataclass
from uuid import UUID

from sluice_contracts.views import ViewDefinition
from sluice_core.errors import SluiceError


@dataclass(frozen=True)
class ColumnMeta:
    column_id: UUID
    table_id: UUID
    table_name: str
    name: str
    tier: int  # 1 low, 2 moderate, 3 sensitive


def validate_definition(d: ViewDefinition, cols: dict[UUID, ColumnMeta], granted_tables: set[UUID],
                        view_max_rows: int) -> None:
    """Raises no_grant, column_not_allowed or bad_request. view_max_rows is passed in (it is a platform setting
    that may be unset, and callers read it with sluice_database.settings.get_setting)."""
    for t in d.tables:
        if t not in granted_tables:
            raise SluiceError("no_grant", "you have no grant for one of the tables", {"table_id": str(t)})
    for c in d.columns:
        meta = cols.get(c.column_id)
        if meta is None or meta.table_id not in d.tables:
            raise SluiceError("column_not_allowed", "a column is not part of the chosen tables", {"column_id": str(c.column_id)})
        if meta.tier >= 2 and not (c.justification and c.justification.strip()):
            raise SluiceError("column_not_allowed", f"column {meta.name!r} is tier {meta.tier} and needs a justification",
                           {"column_id": str(c.column_id), "tier": meta.tier})
    if d.row_limit > view_max_rows:
        raise SluiceError("bad_request", f"row_limit is above the maximum of {view_max_rows}", {"max": view_max_rows})
    if len(d.tables) > 1 and len(d.joins) < len(d.tables) - 1:
        raise SluiceError("bad_request", "every extra table needs a join")


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def build_sql(d: ViewDefinition, cols: dict[UUID, ColumnMeta]) -> str:
    """Deterministic SELECT for a validated definition. Identifiers are quoted, values never inlined except via
    the row limit. Filters and joins reference columns by id so no free text reaches the SQL."""
    sel = sorted(d.columns, key=lambda c: str(c.column_id))
    names = [f"{_q(cols[c.column_id].table_name)}.{_q(cols[c.column_id].name)}" for c in sel]
    tables = sorted({cols[c.column_id].table_name for c in d.columns} | {_table_of(d, cols, t) for t in d.tables if _table_of(d, cols, t)})
    first = tables[0]
    sql = f"SELECT {', '.join(names)} FROM {_q(first)}"
    seen = {first}
    for j in d.joins:
        lt, rt = cols[j.left_column_id], cols[j.right_column_id]
        new = rt.table_name if lt.table_name in seen else lt.table_name
        if new in seen:
            continue
        seen.add(new)
        sql += f" JOIN {_q(new)} ON {_q(lt.table_name)}.{_q(lt.name)} = {_q(rt.table_name)}.{_q(rt.name)}"
    ops = {"=": "=", "!=": "<>", "<": "<", "<=": "<=", ">": ">", ">=": ">="}
    where = []
    for f in d.filters:
        c = cols[f.column_id]
        ref = f"{_q(c.table_name)}.{_q(c.name)}"
        if f.op in ops:
            where.append(f"{ref} {ops[f.op]} {_lit(f.value)}")
        elif f.op == "is_null":
            where.append(f"{ref} IS NULL")
        elif f.op == "not_null":
            where.append(f"{ref} IS NOT NULL")
        elif f.op == "in" and isinstance(f.value, list) and f.value:
            where.append(f"{ref} IN ({', '.join(_lit(v) for v in f.value)})")
        elif f.op == "between" and isinstance(f.value, list) and len(f.value) == 2:
            where.append(f"{ref} BETWEEN {_lit(f.value[0])} AND {_lit(f.value[1])}")
        else:
            raise SluiceError("bad_request", f"filter on {c.name!r} has an invalid value for {f.op!r}")
    if where:
        sql += " WHERE " + " AND ".join(sorted(where))
    if d.group_by:
        sql += " GROUP BY " + ", ".join(f"{_q(cols[g].table_name)}.{_q(cols[g].name)}" for g in sorted(d.group_by, key=str))
    return sql + f" LIMIT {int(d.row_limit)}"


def _table_of(d, cols, table_id):
    for m in cols.values():
        if m.table_id == table_id:
            return m.table_name
    return None


def _lit(v) -> str:
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return "'" + v.replace("'", "''") + "'"
    raise SluiceError("bad_request", "filter values must be numbers, booleans or text")
