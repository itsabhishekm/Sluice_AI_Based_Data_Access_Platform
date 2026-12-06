import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from check_boundaries import ROOT, check  # noqa: E402


def make(tmp_path, rel, code):
    p = tmp_path / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(code)


def test_real_repo_is_clean():
    assert check(ROOT) == []


def test_model_import_outside_gateways_fails(tmp_path):
    make(tmp_path, "packages/agents/a.py", "import openai\n")
    make(tmp_path, "packages/ai_gateway/g.py", "import openai\n")
    out = check(tmp_path)
    assert len(out) == 1 and "agents" in out[0]


def test_db_import_outside_database_fails_but_allowed_in_database_and_sql_firewall(tmp_path):
    make(tmp_path, "apps/api/x.py", "from sqlalchemy import text\n")
    make(tmp_path, "packages/database/x.py", "import sqlalchemy\n")
    make(tmp_path, "packages/sql_firewall/x.py", "import psycopg\n")
    out = check(tmp_path)
    assert len(out) == 1 and "apps/api" in out[0]


def test_package_importing_evals_fails(tmp_path):
    make(tmp_path, "packages/guardrails/x.py", "import evals.harness\n")
    make(tmp_path, "evals/harness/y.py", "import sluice_core\n")
    assert len(check(tmp_path)) == 1
