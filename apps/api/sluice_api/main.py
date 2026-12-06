"""API skeleton: /healthz, a request_id on every response, and the one error shape from Part 2."""
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sluice_contracts.common import ErrorBody, ErrorResponse
from sluice_core.errors import SluiceError
from sluice_core.logs import get_logger
from sluice_core.logs import request_id as request_id_var

log = get_logger("api")


def _body(code: str, message: str, detail: dict, request: Request) -> dict:
    rid = getattr(request.state, "request_id", None)
    return ErrorResponse(error=ErrorBody(code=code, message=message, detail=detail, request_id=rid)).model_dump()


def create_app(deps=None) -> FastAPI:
    app = FastAPI(title="Sluice API")
    app.state.deps = deps
    if deps is not None:
        from .routes import router
        app.include_router(router)
        from .routes_portal import router as portal_router
        app.include_router(portal_router)

    @app.middleware("http")
    async def request_id(request: Request, call_next):
        request.state.request_id = request.headers.get("X-Request-Id") or uuid.uuid4().hex
        token = request_id_var.set(request.state.request_id)
        started = time.perf_counter()
        log.step("request in", method=request.method, path=request.url.path)
        try:
            tracer = getattr(app.state.deps, "tracer", None) if app.state.deps is not None else None
            if tracer is None:
                response = await call_next(request)
            else:
                # Only the method, the route and the request id are traced: never the body, the query string or a token.
                with tracer.span("http.request", method=request.method, path=request.url.path, request_id=request.state.request_id):
                    response = await call_next(request)
            response.headers["X-Request-Id"] = request.state.request_id
            ms = round((time.perf_counter() - started) * 1000)
            (log.warn if response.status_code >= 400 else log.info)("request out", method=request.method, path=request.url.path,
                                                                    status=response.status_code, ms=ms)
            return response
        finally:
            request_id_var.reset(token)

    @app.exception_handler(SluiceError)
    async def sluice_error(request: Request, exc: SluiceError):
        log.decision("request refused", code=exc.code, status=exc.status, path=request.url.path)
        return JSONResponse(_body(exc.code, exc.message, exc.detail, request), status_code=exc.status, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation(request: Request, exc: RequestValidationError):
        return JSONResponse(_body("bad_request", "invalid request", {"errors": jsonable(exc.errors())}, request), status_code=400)

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    return app


def jsonable(errors):
    return [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in errors]


app = create_app()  # NO wiring and NO /v1 routes: run the server as `uvicorn sluice_api.server:app` (wiring is built in sluice_api.wiring.build_app)
