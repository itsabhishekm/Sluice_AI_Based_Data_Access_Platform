"""Endpoints behind the visitor explorer, the researcher pages and the admin pages that read more than the original routes did."""
import os
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sluice_core.auth import Principal, sign_token
from sluice_core.errors import SluiceError
from sluice_core.logs import get_logger
from sluice_database import access, apikeys, credentials, portal

from .routes import deps, require

router = APIRouter(prefix="/v1")
log = get_logger("api")


# ---- visitor and catalog --------------------------------------------------------------------------------------------------------

@router.get("/visitor/catalog")
def visitor_catalog(d=Depends(deps)):
    with d.control.connect() as c:
        return portal.visitor_catalog(c)


@router.get("/catalog/datasets")
def datasets(d=Depends(deps), p: Principal = Depends(require("researcher"))):
    with d.control.connect() as c:
        return {"datasets": portal.dataset_choices(c), "topics": portal.topics(c)}


# ---- researcher: profile and own request ------------------------------------------------------------------------------------------

class ProfileIn(BaseModel):
    full_name: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=40)
    person_role: str | None = None
    affiliation_org: str | None = Field(default=None, max_length=200)
    affiliation_dept: str | None = Field(default=None, max_length=200)
    orcid: str | None = Field(default=None, max_length=40)
    profile_url: str | None = Field(default=None, max_length=300)


@router.get("/me/profile")
def my_profile(d=Depends(deps), p: Principal = Depends(require("researcher"))):
    with d.control.connect() as c:
        return portal.get_profile(c, UUID(p.user_id))


@router.put("/me/profile")
def save_profile(body: ProfileIn, d=Depends(deps), p: Principal = Depends(require("researcher"))):
    with d.control.begin() as c:
        return portal.update_profile(c, UUID(p.user_id), body.model_dump(exclude_unset=True))


@router.get("/me/access-request")
def my_request(d=Depends(deps), p: Principal = Depends(require("researcher"))):
    with d.control.connect() as c:
        return {"request": portal.my_request(c, UUID(p.user_id)), "can_submit": portal.can_resubmit(c, UUID(p.user_id))}


class TextIn(BaseModel):
    body: str = Field(min_length=1, max_length=4000)


@router.post("/me/access-request/reply")
def reply(body: TextIn, d=Depends(deps), p: Principal = Depends(require("researcher"))):
    with d.control.begin() as c:
        portal.reply_to_question(c, UUID(p.user_id), body.body)
    return {"ok": True}


@router.post("/me/access-request/appeal")
def appeal(body: TextIn, d=Depends(deps), p: Principal = Depends(require("researcher"))):
    with d.control.begin() as c:
        portal.appeal(c, UUID(p.user_id), body.body)
    return {"ok": True}


# ---- researcher: views ------------------------------------------------------------------------------------------------------------

@router.get("/views/{view_id}/history")
def view_history(view_id: UUID, d=Depends(deps), p: Principal = Depends(require("researcher"))):
    with d.control.connect() as c:
        return portal.view_history(c, UUID(p.user_id), view_id)


@router.post("/views/{view_id}/deactivate")
def view_deactivate(view_id: UUID, d=Depends(deps), p: Principal = Depends(require("researcher"))):
    with d.control.begin() as c:
        portal.deactivate_view(c, UUID(p.user_id), view_id)
    return {"retired": True}


@router.post("/views/{view_id}/keys/rotate", status_code=201)
def key_rotate(view_id: UUID, d=Depends(deps), p: Principal = Depends(require("researcher"))):
    """Revoke the active key and make a new one in the same transaction. The new key is shown once."""
    uid = UUID(p.user_id)
    with d.control.begin() as c:
        old = portal.active_key_for_view(c, uid, view_id)
        if old is not None:
            apikeys.revoke_key(c, old, uid)
        kid, plain = apikeys.create_key(c, uid, view_id)
    log.decision("api key rotated", view=str(view_id), new_key=str(kid))
    return {"key_id": str(kid), "api_key": plain, "note": "This is the only time the key is shown."}


class SampleIn(BaseModel):
    column_ids: list[UUID] = Field(max_length=60)
    rows: int = Field(default=12, ge=1, le=20)


@router.post("/views/sample")
def view_sample(body: SampleIn, d=Depends(deps), p: Principal = Depends(require("researcher"))):
    with d.control.connect() as c:
        return portal.sample_rows(c, d.data, UUID(p.user_id), body.column_ids, body.rows)


class RedeclareIn(BaseModel):
    table_ids: list[UUID]
    months: int
    consent_version: str
    form_version: str
    answers: dict


@router.post("/me/access-request/redeclare", status_code=201)
def redeclare(body: RedeclareIn, d=Depends(deps), p: Principal = Depends(require("researcher"))):
    """A new version of the declaration. The earlier request stays on record; the new one goes through review again."""
    with d.control.begin() as c:
        if not portal.can_resubmit(c, UUID(p.user_id)):
            raise SluiceError("request_open", "you already have an open request")
        rid = access.submit_request(c, UUID(p.user_id), body.table_ids, body.months, body.consent_version, body.form_version, answers=body.answers, kind="redeclare")
    return {"request_id": str(rid)}


# ---- sign-up ----------------------------------------------------------------------------------------------------------------------

class RegisterIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)


@router.post("/auth/register", status_code=201)
def register(body: RegisterIn, request: Request, d=Depends(deps)):
    """Create a researcher account and sign it in. The new user then fills in the access request; they have no data access until it is approved."""
    ip = request.client.host if request.client else "unknown"
    key = f"register:{ip}"
    if d.limits.get(key) >= 10:
        raise SluiceError("rate_limited", "too many sign-ups from this address; try again later", {"retry_after": 3600}, {"Retry-After": "3600"})
    d.limits.incr(key, 3600)
    with d.control.begin() as c:
        uid, role = credentials.register(c, body.email, body.password)
    return {"access_token": sign_token(d.secret, str(uid), role, d.token_ttl), "token_type": "bearer", "expires_in": d.token_ttl, "role": role, "user_id": str(uid)}


# ---- demo helper ------------------------------------------------------------------------------------------------------------------

@router.get("/dev/demo-logins")
def demo_logins(d=Depends(deps)):
    """The demo accounts saved by the mock-data seed, so the sign-in screen can fill them in. Only on demo, dev and test systems;
    anywhere else this does not exist (404)."""
    if os.environ.get("SLUICE_ENV") not in ("demo", "dev", "test"):
        raise SluiceError("not_found", "not found")
    with d.control.connect() as c:
        return {"logins": portal.demo_logins(c)}
