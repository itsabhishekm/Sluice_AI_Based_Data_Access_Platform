from uuid import uuid4

import pytest
from sluice_contracts.views import Join, Predicate, ViewColumn, ViewDefinition
from sluice_core.errors import SluiceError
from sluice_sql_firewall import Allowed, check_sql
from sluice_view_builder import ColumnMeta, build_sql, validate_definition

T1, T2 = uuid4(), uuid4()
C_ID, C_SP, C_NAME, C_LAB = uuid4(), uuid4(), uuid4(), uuid4()
COLS = {C_ID: ColumnMeta(C_ID, T1, "samples", "id", 1), C_SP: ColumnMeta(C_SP, T1, "samples", "species", 1),
        C_NAME: ColumnMeta(C_NAME, T1, "samples", "patient_name", 3), C_LAB: ColumnMeta(C_LAB, T2, "labs", "lab_id", 1)}


def d(**kw):
    base = dict(tables=[T1], columns=[ViewColumn(column_id=C_ID), ViewColumn(column_id=C_SP)], row_limit=100)
    return ViewDefinition(**{**base, **kw})


def code(defn, granted=None, max_rows=1000):
    with pytest.raises(SluiceError) as e:
        validate_definition(defn, COLS, granted if granted is not None else {T1, T2}, max_rows)
    return e.value.code


def test_valid_definition_passes():
    validate_definition(d(), COLS, {T1}, 1000)


def test_ungranted_table_rejected():
    assert code(d(), granted=set()) == "no_grant"


def test_sensitive_column_needs_justification():
    assert code(d(columns=[ViewColumn(column_id=C_NAME)])) == "column_not_allowed"
    validate_definition(d(columns=[ViewColumn(column_id=C_NAME, justification="needed for linkage study")]), COLS, {T1}, 1000)


def test_column_from_other_table_rejected():
    assert code(d(columns=[ViewColumn(column_id=C_LAB)])) == "column_not_allowed"


def test_row_limit_and_missing_join():
    assert code(d(row_limit=5000), max_rows=1000) == "bad_request"
    assert code(d(tables=[T1, T2], columns=[ViewColumn(column_id=C_ID), ViewColumn(column_id=C_LAB)])) == "bad_request"


def test_sql_is_deterministic_and_passes_the_filter():
    a = d(filters=[Predicate(column_id=C_SP, op="=", value="O'Brien")])
    b = d(columns=[ViewColumn(column_id=C_SP), ViewColumn(column_id=C_ID)], filters=[Predicate(column_id=C_SP, op="=", value="O'Brien")])
    assert build_sql(a, COLS) == build_sql(b, COLS)
    sql = build_sql(a, COLS)
    assert "'O''Brien'" in sql
    r = check_sql(sql, Allowed({"samples": frozenset({"id", "species"})}), 100)
    assert r.tables == ["samples"]


def test_join_sql_filter_ok():
    defn = d(tables=[T1, T2], columns=[ViewColumn(column_id=C_ID), ViewColumn(column_id=C_LAB)],
             joins=[Join(left_table_id=T1, right_table_id=T2, left_column_id=C_ID, right_column_id=C_LAB)])
    sql = build_sql(defn, COLS)
    check_sql(sql, Allowed({"samples": frozenset({"id"}), "labs": frozenset({"lab_id"})}), 100)


def test_filter_value_types_are_restricted():
    with pytest.raises(SluiceError):
        build_sql(d(filters=[Predicate(column_id=C_SP, op="=", value={"x": 1})]), COLS)
