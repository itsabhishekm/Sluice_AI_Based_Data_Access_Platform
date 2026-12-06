import pytest
from sluice_core.errors import CATALOG, SluiceError, rate_limited


def test_status_comes_from_catalog():
    assert SluiceError("no_grant").status == 403
    assert SluiceError("blocked_by_guardrail").status == 451
    assert len(CATALOG) == 20   # the design codes, minus visitor_limit_reached (visitor limit removed), plus email_taken


def test_unknown_code_rejected():
    with pytest.raises(ValueError):
        SluiceError("teapot")


def test_rate_limited_sets_retry_after():
    e = rate_limited(30)
    assert e.status == 429 and e.headers["Retry-After"] == "30" and e.detail["retry_after"] == 30
