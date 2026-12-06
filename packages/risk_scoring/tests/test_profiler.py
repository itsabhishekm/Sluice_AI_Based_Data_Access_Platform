from uuid import uuid4

import pytest
from sluice_contracts.access import CheckResult, Evidence
from sluice_risk_scoring import build_report, exposure_from_tiers


def chk(key, comp, score, status="scored", reason=None):
    ev = [Evidence(kind="quote", text=f"{key} evidence")] if status == "scored" else []
    return CheckResult(request_id=uuid4(), check_key=key, component=comp, status=status,
                       score=score if status == "scored" else None, evidence=ev, not_checked_reason=reason, method="rule")


def good():
    return [chk("interest_to_intent", "consistency", .9), chk("identity_affiliation", "verification", .9),
            chk("intent_to_data", "exposure", .1), chk("text_specificity", "specificity", .9)]


def report(checks, **kw):
    return build_report(uuid4(), "r1", uuid4(), checks, **kw)


def test_strong_application_is_low_risk_and_standard():
    r = report(good())
    assert r.band == "low" and r.suggested_action == "approve_standard" and r.risk_index < 33 and r.confidence == "high"


def test_exposure_from_tiers_uses_most_sensitive():
    assert exposure_from_tiers([1, 2]) == 0.6 and exposure_from_tiers([1, 3, 2]) == 1.0 and exposure_from_tiers([]) == 0.0


def test_verification_floor_forces_high_band():
    cs = good()
    cs[1] = chk("identity_affiliation", "verification", .2)
    cs[0] = chk("interest_to_intent", "consistency", 1.0)
    r = report(cs)
    assert r.floor_applied == "verification" and r.band == "high" and r.risk_index >= 67


def test_zero_verification_suggests_decline():
    cs = good()
    cs[1] = chk("identity_affiliation", "verification", 0.0)
    assert report(cs).suggested_action == "decline_with_reason"


def test_not_checked_lowers_confidence_and_lists_missing_item():
    cs = good() + [chk("authorship_links", "verification", None, "not_checked", "no link supplied")]
    r = report(cs + [chk("duplication", "specificity", None, "not_checked", "x"), chk("domain_consistency", "consistency", None, "not_checked", "y")])
    assert r.confidence in ("medium", "low")
    assert any(m.text == "no link supplied" for m in r.missing_items)
    assert all(m.would_lower_score_by >= 0 for m in r.missing_items)


def test_bad_weights_rejected():
    with pytest.raises(ValueError):
        report(good(), weights={"consistency": 1})


def test_high_exposure_raises_risk():
    low = report(good())
    cs = good()
    cs[2] = chk("intent_to_data", "exposure", 1.0)
    assert report(cs).risk_index > low.risk_index
