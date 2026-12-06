"""Lets `python -m evals.harness.run_*` find the project packages the same way pytest does (pyproject.toml pythonpath)."""
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["pytest"]["ini_options"]["pythonpath"]:
    if str(ROOT / p) not in sys.path:
        sys.path.insert(0, str(ROOT / p))
