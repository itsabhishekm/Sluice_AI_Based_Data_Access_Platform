from fastapi.testclient import TestClient
from sluice_api.main import create_app
from sluice_core.errors import SluiceError, rate_limited


def client():
    app = create_app()

    @app.get("/boom")
    def boom():
        raise SluiceError("no_grant", "no grant for this table", {"table": "t"})

    @app.get("/slow")
    def slow():
        raise rate_limited(12)

    @app.get("/n/{n}")
    def n(n: int):
        return {"n": n}
    return TestClient(app)


def test_healthz_and_request_id_header():
    r = client().get("/healthz")
    assert r.json() == {"status": "ok"} and r.headers["X-Request-Id"]


def test_sluice_error_renders_shared_shape_with_request_id():
    r = client().get("/boom", headers={"X-Request-Id": "trace-9"})
    assert r.status_code == 403
    assert r.json() == {"error": {"code": "no_grant", "message": "no grant for this table",
                                  "detail": {"table": "t"}, "request_id": "trace-9"}}


def test_rate_limit_has_retry_after_header():
    r = client().get("/slow")
    assert r.status_code == 429 and r.headers["Retry-After"] == "12"


def test_validation_error_uses_bad_request_shape():
    r = client().get("/n/abc")
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_request"
