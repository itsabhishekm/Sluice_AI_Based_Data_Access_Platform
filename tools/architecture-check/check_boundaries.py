"""Enforces the boundary rules from Part 8. Run: python tools/architecture-check/check_boundaries.py

1. Model-provider SDKs (openai, anthropic, litellm, langchain_*) are imported only in packages/ai_gateway.
2. Database drivers (sqlalchemy, psycopg, asyncpg) are imported only in packages/database and packages/sql_firewall,
   plus the migration runner under database/migrations and tests.
3. No package imports evals.
"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODEL_LIBS = {"openai", "anthropic", "litellm", "langchain", "langchain_core", "langchain_openai", "langchain_anthropic", "langgraph"}
DB_LIBS = {"sqlalchemy", "psycopg", "psycopg2", "asyncpg"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv"}


def imports(path: Path) -> set[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError:
        return set()
    found = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            found |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
            found.add(n.module.split(".")[0])
    return found


def zone(rel: Path) -> str:
    parts = rel.parts
    if "tests" in parts:
        return "tests"
    if parts[0] == "packages" and len(parts) > 1:
        return parts[1]
    if parts[0] in ("apps", "evals", "database", "scripts", "tools"):
        return parts[0]
    return "other"


def check(root: Path = ROOT) -> list[str]:
    problems = []
    for py in root.rglob("*.py"):
        rel = py.relative_to(root)
        if SKIP_DIRS & set(rel.parts):
            continue
        z, libs = zone(rel), imports(py)
        if z != "tests":
            if libs & MODEL_LIBS and z != "ai_gateway":
                problems.append(f"{rel}: model library {sorted(libs & MODEL_LIBS)} outside packages/ai_gateway")
            ok_db = z in ("database", "sql_firewall") or rel.parts[:2] == ("database", "migrations")
            if libs & DB_LIBS and not ok_db:
                problems.append(f"{rel}: database driver {sorted(libs & DB_LIBS)} outside packages/database or packages/sql_firewall")
        if z not in ("evals", "tests") and "evals" in libs:
            problems.append(f"{rel}: imports evals (evals may import packages, never the reverse)")
    return problems


if __name__ == "__main__":
    bad = check()
    print("\n".join(bad) if bad else "boundaries ok")
    sys.exit(1 if bad else 0)
