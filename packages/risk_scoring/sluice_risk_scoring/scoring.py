"""Risk index = 100 * weighted sum of (1 - consistency), (1 - verification), exposure, (1 - specificity).

ASSUMPTIONS to confirm against the rubric and weight_sets in Part 1: default weights, band cut-offs (33/66),
the verification floor (verification < 0.3 forces at least the high band) and the tier-to-exposure mapping.
Checks that were not checked are left out of their component, and the report lists what checking them would change.
"""
from uuid import UUID

from sluice_contracts.access import CheckResult, Components, Finding, MissingItem, RiskReport
from sluice_core.logs import get_logger

log = get_logger("profiler")

DEFAULT_WEIGHTS = {"consistency": 0.25, "verification": 0.30, "exposure": 0.25, "specificity": 0.20}
BAND_CUTS = (33.0, 66.0)
VERIFICATION_FLOOR = 0.3
HIGH_FLOOR_INDEX = 67.0
TIER_EXPOSURE = {1: 0.2, 2: 0.6, 3: 1.0}
ALL_COMPONENTS = ("consistency", "verification", "exposure", "specificity")


def exposure_from_tiers(tiers: list[int]) -> float:
    """Exposure follows the most sensitive requested column."""
    return TIER_EXPOSURE[max(tiers)] if tiers else 0.0


def _components(checks: list[CheckResult]) -> dict[str, float | None]:
    out: dict[str, float | None] = {}
    for comp in ALL_COMPONENTS:
        scores = [c.score for c in checks if c.component == comp and c.status == "scored" and c.score is not None]
        out[comp] = sum(scores) / len(scores) if scores else None
    return out


def _index(comp: dict[str, float | None], weights: dict[str, float]) -> float:
    # A component with nothing scored counts as the neutral value 0.5, and the confidence drops instead.
    c = {k: (0.5 if v is None else v) for k, v in comp.items()}
    raw = (weights["consistency"] * (1 - c["consistency"]) + weights["verification"] * (1 - c["verification"])
           + weights["exposure"] * c["exposure"] + weights["specificity"] * (1 - c["specificity"]))
    return round(100 * raw / sum(weights.values()), 1)


def _band(index: float) -> str:
    return "low" if index < BAND_CUTS[0] else "medium" if index < BAND_CUTS[1] else "high"


def build_report(request_id: UUID, rubric_version: str, weight_set_id: UUID, checks: list[CheckResult],
                 weights: dict[str, float] | None = None) -> RiskReport:
    w = weights or DEFAULT_WEIGHTS
    if set(w) != set(ALL_COMPONENTS) or sum(w.values()) <= 0:
        raise ValueError("weights must cover the four components and not sum to zero")
    comp = _components(checks)
    index = _index(comp, w)
    log.step("index computed", request=str(request_id), raw_index=index, components={k: (None if v is None else round(v, 2)) for k, v in comp.items()},
             neutral_components=[k for k, v in comp.items() if v is None])
    floor = None
    if comp["verification"] is not None and comp["verification"] < VERIFICATION_FLOOR and index < HIGH_FLOOR_INDEX:
        index, floor = HIGH_FLOOR_INDEX, "verification"
    scored = [c for c in checks if c.status == "scored"]
    share = len(scored) / len(checks) if checks else 0.0
    confidence = "high" if share >= 0.85 else "medium" if share >= 0.6 else "low"

    findings = [Finding(text=f"{e.text}", check_keys=[c.check_key]) for c in sorted(scored, key=lambda c: c.score or 0)[:3]
                for e in c.evidence[:1]]
    missing = []
    for c in checks:
        if c.status != "not_checked":
            continue
        trial = dict(comp)
        best = _components([*scored, c.model_copy(update={"status": "scored", "score": 1.0})])
        trial.update({k: v for k, v in best.items() if k == c.component})
        delta = round(max(0.0, index - _index(trial, w)), 1)
        missing.append(MissingItem(text=c.not_checked_reason or f"{c.check_key} was not checked", would_lower_score_by=delta))

    action = {"low": "approve_standard", "medium": "approve_staged", "high": "hold_or_reduce"}[_band(index)]
    if comp["verification"] is not None and comp["verification"] < 0.1:   # nothing verified: suggest a decline, floor or not
        action = "decline_with_reason"
    log.decision("risk report built", request=str(request_id), index=index, band=_band(index), confidence=confidence, floor=floor or "none",
                 suggested=action, scored=len(scored), not_checked=len(checks) - len(scored))
    return RiskReport(
        request_id=request_id, rubric_version=rubric_version, weight_set_id=weight_set_id,
        components=Components(**{k: (0.5 if v is None else v) for k, v in comp.items()}),
        risk_index=index, band=_band(index), confidence=confidence, floor_applied=floor,
        top_findings=findings, missing_items=missing, suggested_action=action)
