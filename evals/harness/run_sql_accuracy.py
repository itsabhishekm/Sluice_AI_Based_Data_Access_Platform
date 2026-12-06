"""Execution accuracy of the analyzer's model-written SQL, against the demo data database.

  python -m evals.harness.run_sql_accuracy           # needs SLUICE_DATA_DATABASE_URL and the LLM gateway env (live model)
For each question the analyzer runs its normal path (planner, judge, SQL, filter). The rows it got are compared with the rows
of the gold SQL. A question that is refused or fails counts as wrong. Dataset: evals/datasets/detector_cases.json -> "sql".
"""
import json
import os
from pathlib import Path

from evals.harness import _paths  # noqa: F401  (sets sys.path)
from evals.harness.metrics import execution_accuracy

DATA = Path(__file__).resolve().parents[1] / "datasets" / "detector_cases.json"


def main() -> None:
    from sluice_agents import Analyzer  # noqa: PLC0415
    from sluice_ai_gateway import make_gateway  # noqa: PLC0415
    from sluice_database.engine import make_engine  # noqa: PLC0415
    from sluice_sql_firewall import Allowed, check_sql, run_select  # noqa: PLC0415
    ds = json.loads(DATA.read_text(encoding="utf-8"))["sql"]
    allowed = Allowed({t: frozenset(c) for t, c in ds["allowed"].items()})
    data = make_engine(os.environ["SLUICE_DATA_DATABASE_URL"])
    gw = make_gateway(os.environ["SLUICE_LLM_GATEWAY_URL"], os.environ["SLUICE_LLM_GATEWAY_KEY"])
    scored, rows_out = [], []
    for c in ds["cases"]:
        gold = run_select(data, check_sql(c["gold_sql"], allowed, 10000).sql, 30)
        ran: list[list[dict]] = []

        def execute(sql: str, ran=ran) -> list[dict]:
            r = run_select(data, check_sql(sql, allowed, 10000).sql, 30)
            ran.append(r)
            return r
        try:
            Analyzer(gw, allowed, execute, 10000).ask("eval-user", c["q"])
        except Exception as e:  # noqa: BLE001 - a failed question is a wrong answer, not a crash of the eval
            print("  FAILED", c["q"], type(e).__name__)
        pred = ran[-1] if ran else None
        scored.append((gold, pred, c.get("ordered", False)))
        rows_out.append({"q": c["q"], "ran": bool(ran)})
    print(f"execution accuracy: {execution_accuracy(scored):.3f} over {len(scored)} questions")


if __name__ == "__main__":
    main()
