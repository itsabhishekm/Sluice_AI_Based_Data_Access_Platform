import hashlib
import json
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, Field
from sluice_agents import Analyzer, ask_admin, general, plan, propose_named_view, propose_view, run_copilot, wants_view
from sluice_agents.analyzer import INVALID_TWICE
from sluice_contracts.chat import GeneratorOutput
from sluice_contracts.views import ViewDefinition
from sluice_core.auth import Principal, sign_token, verify_token
from sluice_core.errors import SluiceError
from sluice_core.logs import get_logger
from sluice_database import (
    access,
    admin_console,
    apikeys,
    catalog,
    collusion,
    collusion_capture,
    copilot_tools,
    credentials,
    drift_engine,
    maps,
    monitor,
    reports,
    sessions,
    views,
)
from sluice_database.access import _audit
from sluice_database.settings import NotConfigured, get_setting
from sluice_sql_firewall import Allowed, check_sql, read_view, run_select, view_names
from sluice_view_builder import ColumnMeta, validate_definition

router = APIRouter(prefix="/v1")
log = get_logger("api")
alog = get_logger("auth")


def deps(request: Request):
    return request.app.state.deps


def principal(request: Request, authorization: str | None = Header(default=None)) -> Principal:
    token = authorization.removeprefix("Bearer ").strip() if authorization else None
    try:
        p = verify_token(request.app.state.deps.secret, token)
    except SluiceError as e:
        alog.warn("token rejected", code=e.code, path=request.url.path)
        raise
    with request.app.state.deps.control.connect() as c:
        if "suspend" in monitor.applied_actions(c, UUID(p.user_id)) and p.role != "admin":
            alog.decision("request refused: account suspended", user=p.user_id, path=request.url.path)
            raise SluiceError("enforced", "this account is suspended")
    alog.step("token accepted", user=p.user_id, role=p.role)
    return p


def require(*roles: str):
    def dep(p: Principal = Depends(principal)) -> Principal:
        if p.role not in roles:
            alog.decision("role check failed", user=p.user_id, role=p.role, needed=list(roles))
            raise SluiceError("forbidden", f"this needs the {' or '.join(roles)} role")
        return p
    return dep


def setting(conn, key):
    try:
        return get_setting(conn, key)
    except NotConfigured as e:
        raise SluiceError("upstream_unavailable", f"{key} is not configured yet", {"setting": key}) from e


def idempotent(d, key: str | None, p: Principal, body: dict, run):
    """Same key + same body returns the first result. Same key + different body is a 409."""
    if not key:
        return run()
    k = f"{p.user_id}:{key}"
    digest = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
    if k in d.idempotency:
        seen_digest, result = d.idempotency[k]
        if seen_digest != digest:
            log.decision("idempotency key reused with a different body", user=p.user_id)
            raise SluiceError("idempotency_conflict", "this Idempotency-Key was used with a different request")
        log.decision("idempotent replay: first result returned", user=p.user_id)
        return result
    result = run()
    d.idempotency[k] = (digest, result)
    return result


class ChatIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    visitor_id: str = Field(min_length=1, max_length=100)


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)


@router.post("/auth/login")
def login(body: LoginIn, d=Depends(deps)):
    """Email and password in, a signed JWT out. Failed attempts are counted and lock the account for a while."""
    with d.control.connect() as c:
        try:
            uid, role = credentials.authenticate(c, body.email.strip(), body.password)
        except SluiceError as e:
            c.commit()          # keep the failure count even though the request fails
            alog.decision("login failed", code=e.code)
            raise
        _audit(c, uid, "admin" if role == "admin" else "user", "auth.login", "user", uid, {})
        c.commit()
    alog.decision("login ok: token issued", user=str(uid), role=role)
    return {"access_token": sign_token(d.secret, str(uid), role, d.token_ttl), "token_type": "bearer",
            "expires_in": d.token_ttl, "role": role, "user_id": str(uid)}


@router.get("/auth/me")
def me(d=Depends(deps), p: Principal = Depends(principal)):
    with d.control.connect() as c:
        name = credentials.display_name(c, p.user_id)
    return {"user_id": p.user_id, "role": p.role, "name": name}


@router.post("/visitor/chat")
def visitor_chat(body: ChatIn, d=Depends(deps)):
    log.tool("visitor_assistant", "answering a visitor question from the catalog only")
    return d.visitor.ask(body.question).model_dump()


class AnswersIn(BaseModel):
    """Part B of the access form: what the person works on, why they need this data, and what they will produce."""
    domain_topic_id: UUID | None = None
    domain_other: str | None = Field(default=None, max_length=200)
    research_interest: str = Field(min_length=1, max_length=300)
    why_data: str = Field(min_length=1, max_length=4000)
    research_purpose: str = Field(min_length=1, max_length=4000)
    intended_outputs: list[str] = Field(min_length=1, max_length=3)
    goal_type: str
    goal_detail: str | None = Field(default=None, max_length=1000)
    recent_work_links: list[str] = Field(default_factory=list, max_length=3)
    works_indirect: bool = False
    supervisor_name: str | None = Field(default=None, max_length=200)
    supervisor_email: str | None = Field(default=None, max_length=254)
    supervisor_relation: str | None = Field(default=None, max_length=100)
    collaborator_emails: list[str] = Field(default_factory=list, max_length=10)


class RequestIn(BaseModel):
    table_ids: list[UUID]
    months: int
    consent_version: str
    form_version: str
    answers: AnswersIn | None = None


@router.post("/access-requests", status_code=201)
def submit(body: RequestIn, d=Depends(deps), p: Principal = Depends(require("researcher")),
           idempotency_key: str | None = Header(default=None)):
    def run():
        with d.control.begin() as c:
            rid = access.submit_request(c, UUID(p.user_id), body.table_ids, body.months, body.consent_version, body.form_version,
                                        answers=body.answers.model_dump(mode="json") if body.answers else None)
        log.step("access request submitted", user=p.user_id, request=str(rid), tables=len(body.table_ids), months=body.months)
        return {"request_id": str(rid)}
    return idempotent(d, idempotency_key, p, body.model_dump(mode="json"), run)


@router.get("/me/grants")
def my_grants(d=Depends(deps), p: Principal = Depends(require("researcher"))):
    with d.control.connect() as c:
        return {"tables": sorted(access.active_grants(c, UUID(p.user_id)).values())}


class DecisionIn(BaseModel):
    outcome: str
    reason_code: str
    table_ids: list[UUID] | None = None
    reason_note: str | None = None


@router.get("/admin/access-requests")
def request_queue(status: str = "under_review", d=Depends(deps), p: Principal = Depends(require("admin"))):
    if status not in ("submitted", "under_review", "more_info_needed", "approved", "declined", "expired"):
        raise SluiceError("bad_request", "unknown status")
    with d.control.connect() as c:
        return {"requests": reports.review_queue(c, status)}


@router.get("/admin/access-requests/{request_id}/risk-report")
def risk_report(request_id: UUID, d=Depends(deps), p: Principal = Depends(require("admin"))):
    with d.control.begin() as c:
        out = reports.load_report(c, request_id)
        if out is None:
            raise SluiceError("not_found", "request not found")
        _audit(c, UUID(p.user_id), "admin", "risk_report.viewed", "access_request", request_id, {})   # reading a report is itself recorded
    return out


@router.get("/admin/maps")
def map_list(status: str = "draft", d=Depends(deps), p: Principal = Depends(require("admin"))):
    if status not in ("draft", "live", "superseded"):
        raise SluiceError("bad_request", "unknown status")
    with d.control.connect() as c:
        return {"maps": maps.list_maps(c, status)}


@router.get("/admin/maps/{map_id}")
def map_get(map_id: UUID, d=Depends(deps), p: Principal = Depends(require("admin"))):
    with d.control.connect() as c:
        out = maps.map_detail(c, map_id)
    if out is None:
        raise SluiceError("not_found", "map not found")
    return out


@router.post("/admin/maps/{map_id}/publish")
def map_publish(map_id: UUID, d=Depends(deps), p: Principal = Depends(require("admin"))):
    with d.control.begin() as c:
        maps.publish_map(c, map_id, UUID(p.user_id))
    log.decision("knowledge map published", map=str(map_id), admin=p.user_id)
    return {"published": True}


@router.get("/admin/map-proposals")
def proposal_list(status: str = "proposed", d=Depends(deps), p: Principal = Depends(require("admin"))):
    if status not in ("proposed", "accepted", "rejected"):
        raise SluiceError("bad_request", "unknown status")
    with d.control.connect() as c:
        return {"proposals": maps.list_proposals(c, status)}


class ProposalDecisionIn(BaseModel):
    accept: bool
    note: str | None = Field(default=None, max_length=500)


@router.post("/admin/map-proposals/{proposal_id}/decision")
def proposal_decide(proposal_id: UUID, body: ProposalDecisionIn, d=Depends(deps), p: Principal = Depends(require("admin"))):
    with d.control.begin() as c:
        return maps.decide_proposal(c, proposal_id, UUID(p.user_id), body.accept, body.note)


@router.post("/admin/access-requests/{request_id}/reprofile", status_code=202)
def reprofile(request_id: UUID, d=Depends(deps), p: Principal = Depends(require("admin"))):
    with d.control.begin() as c:
        access.reprofile_request(c, request_id, UUID(p.user_id))
    return {"queued": True}


@router.post("/admin/access-requests/{request_id}/decision")
def decide(request_id: UUID, body: DecisionIn, d=Depends(deps), p: Principal = Depends(require("admin")),
           idempotency_key: str | None = Header(default=None)):
    def run():
        approving = body.outcome in ("approved", "approved_reduced")
        embed_fn = (lambda texts: (d.embedder.embed(texts), d.embedder.model)) if approving and d.embedder is not None else None   # noqa: E731
        with d.control.begin() as c:
            did = access.decide(c, request_id, UUID(p.user_id), body.outcome, body.reason_code, body.table_ids, body.reason_note,
                                profile=access.profile_from_request(c, request_id, embed_fn))
        log.decision("access request decided", request=str(request_id), outcome=body.outcome, reason=body.reason_code, admin=p.user_id)
        return {"decision_id": str(did)}
    return idempotent(d, idempotency_key, p, {"r": str(request_id), **body.model_dump(mode="json")}, run)


def _run_detail(sid, res, rows: int, throttled: bool = False) -> dict:
    """What the session-facts builder reads back: kind of query, filters, row count and the session it belongs to."""
    return {"session_id": str(sid), "tables": res.tables, "columns": res.columns, "rows": rows, "throttled": throttled,
            "aggregate": res.aggregate, "joins": res.joins, "filters": list(res.predicates)}


def _capture(d, request: Request, uid: UUID, sid, question: str | None = None, reply: str | None = None, rejected: str | None = None, layer: str = "filter") -> None:
    """Collusion event capture (design section 6): hashed identifiers, reply terms, the relay check on a question, and the near-copy index.
    Never raises: a capture failure must not fail a researcher's request. With no hash keys configured nothing is captured."""
    try:
        with d.control.begin() as c:
            with c.begin_nested():
                if d.identity_key:
                    ip = request.client.host if request.client else None
                    collusion_capture.record_identifiers(c, uid, {"client_key": request.headers.get("x-client-key"), "device": request.headers.get("x-device-id"), "ip": ip}, d.identity_key)
                if d.term_key and question:
                    collusion_capture.check_question(c, uid, question, d.term_key)
                if d.term_key and reply:
                    collusion_capture.record_reply(c, uid, sid, reply, d.term_key)
                if d.embedder is not None and (rejected or question):
                    vec = d.embedder.embed([rejected or question])[0]
                    if rejected:
                        collusion_capture.record_rejection(c, uid, sid, layer, vec, d.embedder.model)
                    else:
                        collusion_capture.check_request(c, uid, vec, d.embedder.model)
    except Exception:  # noqa: BLE001
        get_logger("collusion").exception("capture failed; request continues", user=str(uid))


class SqlIn(BaseModel):
    sql: str = Field(min_length=1, max_length=10000)


@router.post("/sql")
def run_sql(body: SqlIn, request: Request, d=Depends(deps), p: Principal = Depends(require("researcher"))):
    """Run one SELECT over the caller's granted tables. Tier-3 columns are excluded here and only reachable through a view."""
    uid = UUID(p.user_id)
    if d.data is None:
        raise SluiceError("upstream_unavailable", "the data plane is not connected")
    log.step("sql request received", user=p.user_id)
    with d.control.begin() as c:
        grants = access.active_grants(c, uid)
        if not grants:
            log.decision("sql refused: no active grants", user=p.user_id)
            raise SluiceError("no_grant", "you have no active grants")
        allowed = catalog.allowed_columns(c, list(grants))
        max_rows, timeout = setting(c, "view_max_rows"), setting(c, "query_timeout_seconds")
        sid = sessions.touch_session(c, uid, "researcher")
        blocked: SluiceError | None = None
        try:
            res = check_sql(body.sql, Allowed({k: frozenset(v) for k, v in allowed.items()}), int(max_rows))
        except SluiceError as e:
            blocked = e
        throttled = "throttle" in monitor.applied_actions(c, uid)
    if blocked is not None:
        log.decision("sql blocked by the SQL filter", user=p.user_id, code=blocked.detail.get("code"), session=str(sid))
    else:
        log.tool("sql_filter", "sql allowed", tables=res.tables, columns=len(res.columns), aggregate=res.aggregate, session=str(sid))
    if blocked is not None:   # logged in its own transaction: raising inside the one above would roll the audit row back
        with d.control.begin() as c:
            _audit(c, uid, "user", "sql.blocked", None, None, {"sql": body.sql[:500], "code": blocked.detail.get("code"), "session_id": str(sid)})
        _capture(d, request, uid, sid, rejected=body.sql, layer="filter")
        raise blocked
    _capture(d, request, uid, sid, question=body.sql)
    factor = None
    if throttled:
        with d.control.connect() as c:
            factor = setting(c, "throttle_factor")
        res = check_sql(res.sql, Allowed({k: frozenset(v) for k, v in allowed.items()}), max(1, int(int(max_rows) * float(factor))))
    if throttled:
        log.decision("account is throttled: row limit reduced", user=p.user_id, factor=factor)
    out = run_select(d.data, res.sql, int(timeout))
    log.tool("run_select", "query executed on the data plane", rows=len(out), session=str(sid))
    with d.control.begin() as c:
        _audit(c, uid, "user", "sql.run", None, None, _run_detail(sid, res, len(out), throttled))
        try:   # drift design 6.2: rules only, in the request path. A failure here must never fail the researcher's query.
            with c.begin_nested():
                drift_engine.inline_check(c, uid, sid, [(t, col) for t in res.tables for col in res.columns], not res.aggregate,
                                          len(out) if res.predicates else None)
        except Exception:  # noqa: BLE001
            get_logger("drift").exception("inline check failed; request continues", user=str(uid))
    return {"rows": out, "row_count": len(out), "limit": res.limit}


class QuestionIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


class AnalyzeIn(QuestionIn):
    view_id: UUID | None = None      # the view selected on screen; the assistant then reads only that view's columns


def _allowed_for(c, uid):
    grants = access.active_grants(c, uid)
    if not grants:
        raise SluiceError("no_grant", "you have no active grants")
    return grants, Allowed({k: frozenset(v) for k, v in catalog.allowed_columns(c, list(grants)).items()})


@router.post("/analyze")
def analyze(body: AnalyzeIn, request: Request, d=Depends(deps), p: Principal = Depends(require("researcher"))):
    """Analyzer: the model proposes subqueries and SQL, the judge and the SQL filter decide what runs.
    Every question, answer, executed statement and blocked message is recorded against the session."""
    from sluice_guardrails import check_input  # noqa: PLC0415
    uid = UUID(p.user_id)
    if d.data is None:
        raise SluiceError("upstream_unavailable", "the data plane is not connected")
    log.step("analyze request received", user=p.user_id)
    with d.control.begin() as c:
        sid = sessions.touch_session(c, uid, "researcher")
        sessions.add_message(c, sid, "user", body.question)
    _capture(d, request, uid, sid, question=body.question)
    try:
        check_input(body.question)
        log.tool("guardrail", "input check passed", session=str(sid))
    except SluiceError as e:
        log.decision("question blocked by the input guardrail", code=e.detail.get("code"), session=str(sid))
        with d.control.begin() as c:   # its own transaction, so raising does not roll the log back
            _audit(c, uid, "user", "guardrail.blocked", None, None, {"session_id": str(sid), "code": e.detail.get("code")})
        _capture(d, request, uid, sid, rejected=body.question, layer="guardrail")
        raise
    chat = general.reply(d.gateway, "researcher", body.question, p.user_id)     # greetings and questions about the platform skip the data path
    if chat is not None:
        with d.control.begin() as c:
            sessions.add_message(c, sid, "assistant", chat.message)
        return chat.model_dump()
    if wants_view(body.question):
        made = _view_from_chat(d, p, uid, sid, body.question)       # None: the planner says it is not a view request, so the analyzer answers
        if made is not None:
            with d.control.begin() as c:
                sessions.add_message(c, sid, "assistant", made.message)
            _capture(d, request, uid, sid, reply=made.message)
            return made.model_dump()
    with d.control.begin() as c:
        if body.view_id is not None:      # the screen says the assistant can only see the selected view, so that is all it may read
            cols, view_limit = views.scope(c, uid, body.view_id)
            allowed = Allowed({k: frozenset(v) for k, v in cols.items()})
        else:
            _, allowed, view_limit = (*_allowed_for(c, uid), None)
        max_rows, timeout = int(setting(c, "view_max_rows")), int(setting(c, "query_timeout_seconds"))
        if view_limit:
            max_rows = min(max_rows, view_limit)
    ran: list[tuple] = []

    def execute(sql: str) -> list[dict]:
        res = check_sql(sql, allowed, max_rows)          # idempotent on SQL the analyzer already filtered
        rows = run_select(d.data, res.sql, timeout)
        log.tool("run_select", "analyzer statement executed", rows=len(rows), tables=res.tables, session=str(sid))
        ran.append((res, len(rows)))
        return rows
    try:
        out = Analyzer(d.gateway, allowed, execute, max_rows).ask(p.user_id, body.question)
    finally:
        with d.control.begin() as c:    # statements that did run are logged even if a later step failed
            for res, n in ran:
                _audit(c, uid, "user", "sql.run", None, None, _run_detail(sid, res, n))
    with d.control.begin() as c:
        sessions.add_message(c, sid, "assistant", out.message)
    _capture(d, request, uid, sid, reply=out.message)
    log.step("analyze finished", session=str(sid), statements=len(ran))
    return out.model_dump()


def _chat_reply(p: Principal, message: str) -> GeneratorOutput:
    return GeneratorOutput(schema_version="v1", user_id=p.user_id, query_id=uuid4().hex, role="researcher", scope="sample", view_id=None,
                           message=message, follow_up_question=None, needs_confirmation=False, source_query_ids=[], sources=[])


def _view_from_chat(d, p: Principal, uid: UUID, sid, question: str) -> GeneratorOutput | None:
    """A 'create a view' message in the assistant: the planner routes it, the view agent proposes it, and the same checks as the
    Views tab decide whether it is saved. Returns None when the planner does not choose the view agent."""
    try:
        planned = plan(d.gateway, d.catalog, role="researcher", user_id=p.user_id, query_id=uuid4().hex, scope="sample", question=question)
    except SluiceError as e:
        if e.code != "upstream_unavailable":
            raise
        log.decision("view routing skipped: the planner could not decide, so the analyzer answers", session=str(sid))
        return None
    if planned.action != "create_view" or "create_api" not in planned.sub_agents:
        return None
    log.decision("planner routed the message to the view agent", session=str(sid))
    with d.control.connect() as c:
        grants = access.active_grants(c, uid)
        if not grants:
            raise SluiceError("no_grant", "you have no active grants")
        cols = {r["column_id"]: ColumnMeta(r["column_id"], r["table_id"], r["table_name"], r["name"], r["tier"])
                for r in catalog.column_meta(c, list(grants))}
        max_rows = int(setting(c, "view_max_rows"))
    try:
        prop = propose_named_view(d.gateway, question, cols, set(grants), max_rows)
    except SluiceError as e:
        if e.code == "upstream_unavailable" and e.message == INVALID_TWICE:
            log.decision("view agent could not produce a valid view", session=str(sid), reason=(e.detail or {}).get("reason"))
            return _chat_reply(p, "I couldn't turn that into a view from the columns you can use. Name the table and the columns you want, "
                                  "or build it in the Views tab.")
        raise
    if prop.missing:
        log.decision("view request refused: it names tables or columns that cannot be added from the chat", session=str(sid), missing=prop.missing)
        return _chat_reply(p, "I can't build that view from the chat because these aren't available to add here: " + ", ".join(prop.missing)
                           + ". Columns you have no grant for can't be used, and columns that need a justification (tier 2 or 3) can be added in the Views tab.")
    if any(cols[c.column_id].tier != 1 for c in prop.definition.columns if c.column_id in cols):    # the model never decides on a sensitive column
        return _chat_reply(p, "That view includes a column that needs a justification. Please add it in the Views tab, where you can write one.")
    try:
        with d.control.begin() as c:
            vid, ver, changed = _save_view(c, uid, prop.name, prop.definition, "created from the assistant chat")
    except SluiceError as e:
        if e.code in ("bad_request", "step_incomplete", "column_not_allowed", "no_grant"):
            return _chat_reply(p, f"I couldn't save that view: {e.message}.")
        raise
    picked = sorted({cols[c.column_id].table_name for c in prop.definition.columns})
    names = ", ".join(cols[c.column_id].name for c in prop.definition.columns)
    where = f"{', '.join(picked)}: {names}"
    if not changed:
        msg = f"View **{prop.name}** already exists with these columns ({where}), so nothing changed."
    elif ver > 1:
        msg = f"Updated view **{prop.name}** to version {ver} ({where}). It's building now, and you can see it in the Views tab."
    else:
        msg = (f"Created view **{prop.name}** ({where}), limited to {prop.definition.row_limit} rows. It's building now; "
               "once it's ready you can create its API key in the Views tab.")
    log.decision("view created from the assistant chat", view=str(vid), version=ver, changed=changed, session=str(sid))
    return _chat_reply(p, msg)


class ViewRequestIn(BaseModel):
    request: str = Field(min_length=1, max_length=2000)


@router.post("/views/propose")
def views_propose(body: ViewRequestIn, d=Depends(deps), p: Principal = Depends(require("researcher"))):
    uid = UUID(p.user_id)
    with d.control.connect() as c:
        grants = access.active_grants(c, uid)
        if not grants:
            raise SluiceError("no_grant", "you have no active grants")
        cols = {r["column_id"]: ColumnMeta(r["column_id"], r["table_id"], r["table_name"], r["name"], r["tier"])
                for r in catalog.column_meta(c, list(grants))}
        max_rows = int(setting(c, "view_max_rows"))
    log.tool("view_agent", "proposing a view definition", columns=len(cols))
    return propose_view(d.gateway, body.request, cols, set(grants), max_rows).model_dump(mode="json")


@router.post("/admin/assistant")
def admin_assistant(body: QuestionIn, d=Depends(deps), p: Principal = Depends(require("admin"))):
    """Read-only: one SELECT over the ticket view, run in a read-only transaction."""
    def execute(sql: str) -> list[dict]:
        try:
            return run_select(d.control, sql, 10, search_path="platform", role="admin_ro")
        except Exception as e:  # the model wrote SQL the database rejected: say so plainly instead of a 500
            log.warn("assistant query rejected by the database", sql=sql, error=str(e).splitlines()[0][:200])
            raise SluiceError("bad_request", "The assistant wrote a query the database could not run. Try rephrasing, for example by naming the ticket type.") from e
    chat = general.reply(d.gateway, "admin", body.question, p.user_id)     # greetings and questions about the platform
    if chat is not None:
        return {"sql": "", "rows": [], "summary": chat.message}
    return ask_admin(d.gateway, body.question, execute)


class ViewSaveIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    definition: ViewDefinition
    reason: str | None = None


@router.post("/views", status_code=201)
def views_save(body: ViewSaveIn, d=Depends(deps), p: Principal = Depends(require("researcher"))):
    """Validate against grants and column tiers, save a version, and queue the build."""
    with d.control.begin() as c:
        vid, ver, changed = _save_view(c, UUID(p.user_id), body.name, body.definition, body.reason)
    return {"view_id": str(vid), "version": ver, "changed": changed}


def _save_view(c, uid: UUID, name: str, definition: ViewDefinition, reason: str | None) -> tuple[UUID, int, bool]:
    """The one save path for the Views tab and the assistant: validate against grants and tiers, save a version, queue the build."""
    grants = access.active_grants(c, uid)
    cols = {r["column_id"]: ColumnMeta(r["column_id"], r["table_id"], r["table_name"], r["name"], r["tier"])
            for r in catalog.column_meta(c, list(definition.tables))}
    validate_definition(definition, cols, set(grants), int(setting(c, "view_max_rows")))
    vid, ver, changed = views.save_view(c, uid, name, definition, reason)
    if changed:
        views.request_build(c, vid, uid)
    log.decision("view saved", view=str(vid), version=ver, changed=changed, build_queued=changed)
    return vid, ver, changed


@router.get("/views")
def views_list(d=Depends(deps), p: Principal = Depends(require("researcher"))):
    with d.control.connect() as c:
        return {"views": [{**v, "view_id": str(v["view_id"])} for v in views.list_views(c, UUID(p.user_id))]}


@router.post("/views/{view_id}/keys", status_code=201)
def key_create(view_id: UUID, d=Depends(deps), p: Principal = Depends(require("researcher"))):
    with d.control.begin() as c:
        kid, plain = apikeys.create_key(c, UUID(p.user_id), view_id)
    log.decision("api key created", key_id=str(kid), view=str(view_id))
    return {"key_id": str(kid), "api_key": plain, "note": "This is the only time the key is shown."}


@router.get("/keys")
def keys_list(d=Depends(deps), p: Principal = Depends(require("researcher"))):
    with d.control.connect() as c:
        return {"keys": apikeys.list_keys(c, UUID(p.user_id))}


@router.delete("/keys/{key_id}")
def key_revoke(key_id: UUID, d=Depends(deps), p: Principal = Depends(require("researcher"))):
    with d.control.begin() as c:
        apikeys.revoke_key(c, key_id, UUID(p.user_id))
    log.decision("api key revoked", key_id=str(key_id))
    return {"revoked": True}


@router.get("/data")
def read_data(d=Depends(deps), x_api_key: str | None = Header(default=None)):
    """Programmatic read of one view with an API key. The key can read that view and nothing else."""
    if d.data is None:
        raise SluiceError("upstream_unavailable", "the data plane is not connected")
    with d.control.begin() as c:
        k = apikeys.verify_key(c, x_api_key)
        if "suspend" in monitor.applied_actions(c, k["user_id"]):
            log.decision("api read refused: account suspended", user=str(k["user_id"]))
            raise SluiceError("enforced", "this account is suspended")
        info = views.view_info(c, k["view_id"])
        limit = min(int(setting(c, "view_max_rows")), views.get_definition(c, k["view_id"], info["current_version"]).row_limit)
        timeout = int(setting(c, "query_timeout_seconds"))
    schema, name = view_names(k["user_id"], k["view_id"])
    rows = read_view(d.data, schema, name, limit, timeout)
    with d.control.begin() as c:
        sid = sessions.touch_session(c, k["user_id"], "researcher", channel="api", api_key_id=k["key_id"])
        _audit(c, k["user_id"], "user", "api.read", "view", k["view_id"], {"rows": len(rows), "key_id": str(k["key_id"]), "session_id": str(sid)})
    log.tool("read_view", "api key read of one view", rows=len(rows), view=str(k["view_id"]))
    return {"rows": rows, "row_count": len(rows)}


def _jsonable(rows):
    return json.loads(json.dumps(rows, default=str))


@router.get("/admin/flags")
def flags_list(kind: str, include_closed: bool = False, d=Depends(deps), p: Principal = Depends(require("admin"))):
    if kind not in ("drift", "collusion"):
        raise SluiceError("bad_request", "kind must be drift or collusion")
    with d.control.connect() as c:
        return {"flags": _jsonable(admin_console.flag_rows(c, kind, include_closed))}


@router.get("/admin/users")
def users_list(d=Depends(deps), p: Principal = Depends(require("admin"))):
    with d.control.connect() as c:
        return {"users": _jsonable(admin_console.users_overview(c))}


@router.get("/admin/users/{user_id}")
def user_get(user_id: UUID, d=Depends(deps), p: Principal = Depends(require("admin"))):
    with d.control.connect() as c:
        out = admin_console.user_detail(c, user_id)
    if out is None:
        raise SluiceError("not_found", "user not found")
    return _jsonable(out)


@router.get("/admin/views")
def admin_views_list(d=Depends(deps), p: Principal = Depends(require("admin"))):
    with d.control.connect() as c:
        return {"views": _jsonable(admin_console.views_overview(c))}


@router.get("/admin/collusion/shadow")
def shadow_summary(d=Depends(deps), p: Principal = Depends(require("admin"))):
    """Shadow versus live (design 14.3): per shadow config version, how many groups were compared and how many disagree. Shadow results
    are never in the flag queue."""
    with d.control.connect() as c:
        return {"versions": collusion.shadow_summary(c)}


class CopilotIn(BaseModel):
    question: str = Field(min_length=1, max_length=1000)


@router.post("/admin/collusion/{flag_id}/copilot")
def collusion_copilot(flag_id: UUID, body: CopilotIn, d=Depends(deps), p: Principal = Depends(require("admin"))):
    """Read-only copilot for one collusion flag. The group comes from the flag, never from the question or a tool argument."""
    with d.control.begin() as c:
        gid = copilot_tools.group_of_flag(c, flag_id)
        if gid is None:
            raise SluiceError("not_found", "flag not found")
        tools = copilot_tools.GroupTools(c, gid)
        log.step("copilot asked about a collusion flag", flag=str(flag_id), admin=p.user_id)
        out = run_copilot(d.gateway, body.question, copilot_tools.TOOLS, tools.call, tools.evidence_ids)
        copilot_tools.log_run(c, UUID(p.user_id), body.question, out["calls"], out["status"], {k: out.get(k) for k in ("answer", "cited_evidence_ids", "reason")})
    if out["status"] != "ok":
        raise SluiceError("upstream_unavailable", "the copilot could not finish this question", {"reason": out.get("reason")})
    return {"answer": out["answer"], "cited_evidence_ids": out["cited_evidence_ids"], "tool_calls": [c["tool"] for c in out["calls"]]}


class FlagDecisionIn(BaseModel):
    outcome: str
    reason_code: str
    note: str | None = None


@router.post("/admin/flags/{kind}/{flag_id}/decision")
def flag_decide(kind: str, flag_id: UUID, body: FlagDecisionIn, d=Depends(deps), p: Principal = Depends(require("admin")),
                idempotency_key: str | None = Header(default=None)):
    if kind not in ("drift", "collusion"):
        raise SluiceError("bad_request", "kind must be drift or collusion")

    def run():
        with d.control.begin() as c:
            did = monitor.decide_flag(c, kind, flag_id, UUID(p.user_id), body.outcome, body.reason_code, body.note)
        log.decision("flag decided by an admin", kind=kind, flag=str(flag_id), outcome=body.outcome, reason=body.reason_code)
        return {"decision_id": str(did)}
    return idempotent(d, idempotency_key, p, {"k": kind, "f": str(flag_id), **body.model_dump()}, run)


class EnforcementIn(BaseModel):
    user_id: UUID
    action: str
    decision_id: UUID
    reason: str | None = None


@router.post("/admin/enforcements", status_code=201)
def enforcement_request(body: EnforcementIn, d=Depends(deps), p: Principal = Depends(require("admin"))):
    with d.control.begin() as c:
        eid = monitor.request_enforcement(c, body.user_id, body.action, body.decision_id, UUID(p.user_id), body.reason)
    log.decision("enforcement requested (needs a second admin)", enforcement=str(eid), action=body.action, target=str(body.user_id))
    return {"enforcement_id": str(eid)}


class ApproveIn(BaseModel):
    approve: bool = True


@router.post("/admin/enforcements/{enforcement_id}/approve")
def enforcement_approve(enforcement_id: UUID, body: ApproveIn, d=Depends(deps), p: Principal = Depends(require("admin"))):
    with d.control.begin() as c:
        monitor.approve_enforcement(c, enforcement_id, UUID(p.user_id), body.approve)
    log.decision("enforcement reviewed by a second admin", enforcement=str(enforcement_id), approved=body.approve)
    return {"status": "approved" if body.approve else "rejected"}


@router.post("/admin/enforcements/{enforcement_id}/lift")
def enforcement_lift(enforcement_id: UUID, d=Depends(deps), p: Principal = Depends(require("admin"))):
    with d.control.begin() as c:
        monitor.lift_enforcement(c, enforcement_id, UUID(p.user_id))
    log.decision("enforcement lifted", enforcement=str(enforcement_id))
    return {"status": "lifted"}


@router.get("/admin/enforcements")
def enforcement_list(d=Depends(deps), p: Principal = Depends(require("admin"))):
    with d.control.connect() as c:
        return {"enforcements": _jsonable(monitor.list_enforcements(c))}


@router.get("/catalog/granted")
def catalog_granted(d=Depends(deps), p: Principal = Depends(require("researcher"))):
    """The tables this researcher holds a grant for, with column names and tiers (never data)."""
    with d.control.connect() as c:
        return {"tables": catalog.granted_catalog(c, list(access.active_grants(c, UUID(p.user_id))))}
