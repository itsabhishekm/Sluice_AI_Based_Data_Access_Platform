import os

import pytest
from sluice_core.errors import SluiceError
from sluice_sql_firewall import Allowed, check_sql, run_select
from sqlalchemy import create_engine, text

A = Allowed({"samples": frozenset({"id", "species", "year"}), "labs": frozenset({"lab_id", "name"})})


def code(sql, max_rows=100):
    with pytest.raises(SluiceError) as e:
        check_sql(sql, A, max_rows)
    assert e.value.status == 451
    return e.value.detail["code"]


def test_good_select_gets_limit():
    r = check_sql("SELECT species, count(*) AS n FROM samples GROUP BY species", A, 50)
    assert r.limit == 50 and "LIMIT 50" in r.sql and r.tables == ["samples"]


def test_existing_smaller_limit_kept_and_larger_capped():
    assert check_sql("SELECT id FROM samples LIMIT 5", A, 50).limit == 5
    assert check_sql("SELECT id FROM samples LIMIT 5000", A, 50).limit == 50


def test_join_with_aliases_and_ctes_ok():
    check_sql("SELECT s.species, l.name FROM samples s JOIN labs l ON s.id = l.lab_id", A, 10)
    check_sql("WITH x AS (SELECT id FROM samples) SELECT id FROM x", A, 10)


@pytest.mark.parametrize("sql", ["DROP TABLE samples", "DELETE FROM samples", "SELECT 1; SELECT 2",
                                 "UPDATE samples SET year = 1", "SELECT id INTO t FROM samples", "not sql at all ((("])
def test_non_select_blocked(sql):
    assert code(sql) == "not_select"


def test_table_and_column_rules():
    assert code("SELECT id FROM secrets") == "table_not_granted"
    assert code("SELECT patient_name FROM samples") == "column_not_allowed"
    assert code("SELECT * FROM samples") == "column_not_allowed"
    assert code("SELECT s.patient_name FROM samples s") == "column_not_allowed"
    assert code("SELECT id FROM samples WHERE patient_name = 'x'") == "column_not_allowed"
    check_sql("SELECT count(*) FROM samples", A, 10)


def test_unsafe_function_blocked():
    assert code("SELECT pg_sleep(10) FROM samples") == "unsafe_function"
    assert code("SELECT pg_read_file('/etc/passwd') FROM samples") == "unsafe_function"


URL = os.environ.get("SLUICE_TEST_DATABASE_URL")


@pytest.mark.skipif(not URL, reason="SLUICE_TEST_DATABASE_URL is not set")
def test_runner_is_read_only_and_times_out():
    eng = create_engine(URL)
    with eng.begin() as c:
        c.execute(text("CREATE TEMP TABLE IF NOT EXISTS t (id int)"))
    rows = run_select(eng, "SELECT 1 AS one", 5)
    assert rows == [{"one": 1}]
    with pytest.raises(Exception, match="read-only|timeout|cancel"):
        run_select(eng, "SELECT pg_sleep(3)", 1)


def test_runner_rejects_bad_identifiers():
    with pytest.raises(ValueError):
        run_select(None, "SELECT 1", 1, role="admin_ro; DROP TABLE x")


def test_filter_reports_what_kind_of_query_it_was():
    r = check_sql("SELECT species, count(*) AS n FROM samples WHERE year > 2020 AND species = 'h3n2' GROUP BY species", A, 10)
    assert r.aggregate and not r.joins and len(r.predicates) == 2
    plain = check_sql("SELECT id FROM samples", A, 10)
    assert not plain.aggregate and plain.predicates == ()
    j = check_sql("SELECT s.id FROM samples s JOIN labs l ON s.id = l.lab_id", A, 10)
    assert j.joins


def test_boolean_operators_and_case_are_syntax_not_functions():
    check_sql("SELECT id FROM samples WHERE year > 2020 AND species = 'x' OR NOT (year = 1)", A, 10)
    check_sql("SELECT CASE WHEN year > 2020 THEN 'new' ELSE 'old' END AS age FROM samples WHERE year BETWEEN 1 AND 9 AND id IN (1, 2)", A, 10)
    assert code("SELECT id FROM samples WHERE pg_sleep(1) IS NULL AND year > 1") == "unsafe_function"


def test_selects_literal_text_flags_only_text_columns_not_filters():
    from sluice_sql_firewall import selects_literal_text
    assert selects_literal_text("SELECT id, 'made-up reason text' AS reason FROM samples")
    assert selects_literal_text("SELECT CAST('some long literal' AS text) AS x FROM samples")
    assert not selects_literal_text("SELECT id FROM samples WHERE species = 'a long species name here' AND year > 1")
    assert not selects_literal_text("SELECT count(*) AS n FROM samples WHERE species ILIKE '%hana hopeful%'")
    assert not selects_literal_text("not sql at all (")
