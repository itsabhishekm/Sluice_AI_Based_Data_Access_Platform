"""View definitions (Part 2, "ViewDefinition"; Part 1, views.view_versions.definition).

The definition is stored canonically so two saves of the same view hash the same:
tables sorted by id, columns sorted by column_id, filters sorted, then hashed.
ASSUMPTION: the exact field set is not spelled out in one place in Parts 1 and 2, so the fields
below are the union of what Part 1 lists (tables, columns, sorted filter predicates, joins,
group by, row limit) and what Part 2 adds (a justification on every column). Confirm before the
Views package is built.
"""
import hashlib
import json
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class ViewColumn(BaseModel):
    column_id: UUID
    justification: str | None = None   # required by the builder when the column tier is 2 or 3


class Predicate(BaseModel):
    column_id: UUID
    op: Literal["=", "!=", "<", "<=", ">", ">=", "in", "between", "is_null", "not_null"]
    value: object | None = None


class Join(BaseModel):
    left_table_id: UUID
    right_table_id: UUID
    left_column_id: UUID
    right_column_id: UUID


class ViewDefinition(BaseModel):
    tables: list[UUID] = Field(min_length=1)
    columns: list[ViewColumn] = Field(min_length=1)
    filters: list[Predicate] = Field(default_factory=list)
    joins: list[Join] = Field(default_factory=list)
    group_by: list[UUID] = Field(default_factory=list)
    row_limit: int = Field(gt=0)

    def canonical(self) -> dict:
        data = self.model_dump(mode="json")
        data["tables"] = sorted(data["tables"])
        data["columns"] = sorted(data["columns"], key=lambda c: c["column_id"])
        data["filters"] = sorted(data["filters"], key=lambda f: json.dumps(f, sort_keys=True))
        data["group_by"] = sorted(data["group_by"])
        return data

    def def_hash(self) -> str:
        blob = json.dumps(self.canonical(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode()).hexdigest()


class ProposedView(BaseModel):
    """What the view agent returns when a researcher asks the assistant to create a view in plain words."""
    name: str = Field(min_length=1, max_length=80)
    definition: ViewDefinition
    missing: list[str] = Field(default_factory=list)   # tables or columns the request named that are not in the researcher's list
