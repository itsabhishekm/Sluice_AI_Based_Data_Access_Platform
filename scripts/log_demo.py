"""Prints one line of every kind in every component color, so you can check how the logs look in your terminal.
Run:  python scripts/log_demo.py      (SLUICE_LOG_COLOR=1 forces colors; NO_COLOR=1 turns them off)"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages" / "core"))
from sluice_core.logs import COMPONENT_COLOR, get_logger, setup  # noqa: E402

setup("demo", directory=str(Path(__file__).resolve().parents[1] / "logs"))
get_logger("api").step("request in", method="POST", path="/v1/sql")
get_logger("auth").decision("login ok: token issued", role="researcher")
get_logger("sql").decision("SQL filter BLOCKED a statement", code="select_star")
get_logger("agents").tool("judge", "plan judged", round=1, approved=True)
get_logger("gateway").model("necessity", "model answered", messages=2)
get_logger("db").db("rows written", table="drift_flags", n=1)
get_logger("outbox").event("session.closed", "event claimed", queue="drift")
get_logger("drift").decision("drift flag OPENED", level="mild", rules=["R2"])
get_logger("collusion").decision("footprint BREACH", band="high")
get_logger("copilot").step("copilot run started", budget=8)
get_logger("worker").warn("intent model is off: no gateway configured")
get_logger("monitor").alert("event exceeded its attempts; left for an admin", topic="session.closed")
get_logger("worker").error("handler failed")
print("\ncomponents:", ", ".join(COMPONENT_COLOR), file=sys.stderr)
