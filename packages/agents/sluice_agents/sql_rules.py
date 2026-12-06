"""What the text-to-SQL agents are told about writing a query the SQL filter will accept. One text for the analyzer and the admin assistant.

The allowed functions come from the filter itself (SAFE_FUNCTIONS), so this prompt can never promise a function the filter then blocks."""
from sluice_sql_firewall import SAFE_FUNCTIONS

SQL_RULES = (
    "RULES FOR THE SQL. A checker rejects anything that breaks them, and you only get one retry. "
    "1) Write exactly one PostgreSQL SELECT, with no semicolon, no comments and no second statement. "
    "2) Use only the tables and columns you were given, spelled exactly as given. Never SELECT *; name each column. COUNT(*) is fine. "
    f"3) The only functions you may call are: {', '.join(sorted(SAFE_FUNCTIONS))}. Nothing else works: no percentile_cont, percentile_disc, median, mode, "
    "stddev, variance, corr, string_agg, array_agg, to_char, now, current_date, random, generate_series, regexp functions or window functions. "
    "If the question needs one of these, answer with the nearest allowed one (avg instead of median, count with GROUP BY instead of mode) rather than the forbidden one. "
    "4) Answer with aggregates where you can: GROUP BY a column and use count, sum, avg, min or max, then ORDER BY and LIMIT 100. "
    "Use COUNT(DISTINCT column) to count different values, and CAST(column AS numeric) or CAST(column AS integer) to convert types. "
    "5) Do not join to, or select from, any table not in the list. No subqueries on other tables, no CTEs that read other tables, no system tables such as pg_catalog or information_schema. "
    "6) Never change data: no INSERT, UPDATE, DELETE, DROP, CREATE or ALTER. "
    "7) Do not add a column holding made-up literal text or numbers; every output column must come from the given columns or an aggregate of them. "
    "8) Do not try to reach columns you were not given, even if the question asks for them; use only what is allowed. "
    "9) Keep it simple: query one table at a time, with no CTEs, derived tables or subqueries in FROM, and no table alias for anything except a real table. "
    "Never refer to a computed name such as p.row_count or p.total_rows; compute it inline, for example COUNT(*) AS row_count. Several measures go in one SELECT, e.g. "
    "SELECT COUNT(*) AS row_count, COUNT(DISTINCT column) AS distinct_values, MIN(column) AS first, MAX(column) AS last FROM table. "
    "10) This call is for exactly one subquery: reply with exactly one SELECT and never several statements, even if the question has several parts."
)
