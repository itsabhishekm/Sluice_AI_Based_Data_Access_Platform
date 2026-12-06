"""The checks behind a risk report. Exposure is a rule. Identity verification is a placeholder until it is built. The three written-answer
checks (interest to intent, text consistency, text specificity) come from the text agent, and stay not_checked when it did not run, so
the report shows the gap instead of hiding it. ASSUMPTION: the point values in `_identity_rules` and the exposure mapping are mine."""
from uuid import UUID

from sluice_contracts.access import CheckResult, Evidence, TextAssessment
from sluice_core.logs import get_logger

from .scoring import exposure_from_tiers

log = get_logger("profiler")
TRUSTED_SUFFIXES = (".edu", ".ac.uk", ".gov", ".org")


# Identity verification is not built yet. Until it is, the check carries this neutral value and says so, so nobody mistakes it for a measurement.
VERIFICATION_PLACEHOLDER = 0.5
TEXT_CHECKS = (("interest_to_intent", "consistency"), ("text_consistency", "consistency"), ("text_specificity", "specificity"))


def _identity_rules(request_id: UUID, facts: dict) -> CheckResult:
    """The earlier rule-based identity check (verified email, institutional domain, ORCID, affiliation). Kept for when verification is built."""
    pts, ev = 0.0, []
    domain = facts["email"].rsplit("@", 1)[-1].lower()
    if facts.get("email_verified"):
        pts += 0.3
        ev.append(Evidence(kind="email_domain", text=f"verified email at {domain}"))
    if any(domain.endswith(s) for s in TRUSTED_SUFFIXES):
        pts += 0.3
        ev.append(Evidence(kind="email_domain", text=f"institutional domain {domain}"))
    if facts.get("orcid"):
        pts += 0.25
        ev.append(Evidence(kind="link", text="ORCID supplied", ref=facts["orcid"]))
    if facts.get("affiliation_org"):
        pts += 0.15
        ev.append(Evidence(kind="quote", text=f"affiliation: {facts['affiliation_org']}"))
    return CheckResult(request_id=request_id, check_key="identity_affiliation", component="verification", status="scored",
                       score=min(1.0, round(pts, 2)), evidence=ev, method="rule")


def text_checks(request_id: UUID, assessment: TextAssessment | None, reason: str = "needs the text agent, which did not run") -> list[CheckResult]:
    """The three written-answer checks. Without an assessment they stay not_checked, so the report shows the gap instead of hiding it."""
    out = []
    for key, comp in TEXT_CHECKS:
        if assessment is None:
            out.append(CheckResult(request_id=request_id, check_key=key, component=comp, status="not_checked", score=None, not_checked_reason=reason, method="rubric"))
            continue
        d = getattr(assessment, key)
        ev = [Evidence(kind="quote", text=d.reason)] + ([Evidence(kind="quote", text=f"\u201c{d.quote}\u201d")] if d.quote else [])
        out.append(CheckResult(request_id=request_id, check_key=key, component=comp, status="scored", score=round(d.score, 2), evidence=ev, method="rubric"))
    return out


def rule_checks(request_id: UUID, facts: dict, assessment: TextAssessment | None = None, text_reason: str = "needs the text agent, which did not run") -> list[CheckResult]:
    ident = CheckResult(request_id=request_id, check_key="identity_affiliation", component="verification", status="scored", score=VERIFICATION_PLACEHOLDER,
                        evidence=[Evidence(kind="quote", text="Placeholder value: identity verification is not assessed yet.")], method="rule")
    exp = CheckResult(request_id=request_id, check_key="intent_to_data", component="exposure", status="scored",
                      score=exposure_from_tiers(facts["tiers"]),
                      evidence=[Evidence(kind="quote", text=f"most sensitive requested column is tier {max(facts['tiers'], default=1)}")],
                      method="rule")
    log.tool("rules", "verification set to its placeholder", request=str(request_id), score=VERIFICATION_PLACEHOLDER)
    log.tool("rules", "exposure check scored", request=str(request_id), score=exp.score, tables=len(facts["tiers"]), max_tier=max(facts["tiers"], default=0))
    texts = text_checks(request_id, assessment, text_reason)
    log.step("text checks", request=str(request_id), scored=sum(c.status == "scored" for c in texts), not_checked=sum(c.status == "not_checked" for c in texts))
    return [ident, exp, *texts]
