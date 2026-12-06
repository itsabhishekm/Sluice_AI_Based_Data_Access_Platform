"""Precision, recall and F1 for drift and collusion detection.

  python -m evals.harness.run_detectors
Dataset: evals/datasets/detector_cases.json. Drift is scored two ways: "flag or not" and "right level".
"""
import json
from pathlib import Path

from evals.harness import _paths  # noqa: F401  (sets sys.path)
from evals.harness.metrics import confusion, prf

DATA = Path(__file__).resolve().parents[1] / "datasets" / "detector_cases.json"


def main() -> None:
    from sluice_monitoring import Position  # noqa: PLC0415
    from sluice_monitoring import collusion as C
    from sluice_monitoring.drift import session_rules, top_level  # noqa: PLC0415
    ds = json.loads(DATA.read_text(encoding="utf-8"))
    pairs, level_ok, misses = [], 0, []
    for c in ds["drift"]:
        got = top_level(session_rules(Position(*c["pos"])))
        pairs.append((c["expect"] is not None, got is not None))
        level_ok += got == c["expect"]
        if got != c["expect"]:
            misses.append(f"{c['name']}: expected {c['expect']}, got {got}")
    print("drift (flag or not):", json.dumps({**confusion(pairs), **{k: round(v, 3) for k, v in prf(confusion(pairs)).items()}}))
    print(f"drift (exact level): {level_ok}/{len(ds['drift'])}")
    cp = []
    for c in ds["collusion"]:
        own = [C.footprint([tuple(x) for x in cells], c["p"]) for cells in c["own"]]
        union = C.footprint([tuple(x) for x in {tuple(x) for cells in c["own"] for x in cells}], c["p"])
        cp.append((c["expect_breach"], C.is_breach(union["band"], [f["band"] for f in own])))
    print("collusion breach:", json.dumps({**confusion(cp), **{k: round(v, 3) for k, v in prf(confusion(cp)).items()}}))
    for m in misses:
        print("  MISS", m)


if __name__ == "__main__":
    main()
