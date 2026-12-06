"""Sign-in: scrypt password hashes and HS256 JSON Web Tokens.

A token carries sub (user id), role, iss, iat, exp and a random jti. `verify_token` is the only place a token is
read, so moving to an external identity provider (OIDC) later means changing this function and nothing else.
"""
import base64
import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass

import jwt

from .errors import SluiceError

ISSUER = "sluice"
ALGORITHMS = ["HS256"]          # fixed list: never let the token pick its own algorithm
MIN_SECRET_BYTES = 32
MIN_PASSWORD = 12
_N, _R, _P = 2**14, 8, 1


@dataclass(frozen=True)
class Principal:
    user_id: str
    role: str


def _check_secret(secret: str) -> None:
    if len(secret.encode()) < MIN_SECRET_BYTES:
        raise ValueError(f"the signing secret must be at least {MIN_SECRET_BYTES} bytes")


def sign_token(secret: str, user_id: str, role: str, ttl: int = 3600, now: float | None = None) -> str:
    _check_secret(secret)
    iat = int(now if now is not None else time.time())
    claims = {"sub": user_id, "role": role, "iss": ISSUER, "iat": iat, "exp": iat + ttl, "jti": secrets.token_hex(8)}
    return jwt.encode(claims, secret, algorithm="HS256")


def verify_token(secret: str, token: str | None, now: float | None = None) -> Principal:
    if not token:
        raise SluiceError("unauthenticated", "missing token")
    try:
        # PyJWT checks exp against the real clock; a test clock is applied by hand below.
        claims = jwt.decode(token, secret, algorithms=ALGORITHMS, issuer=ISSUER,
                            options={"require": ["sub", "role", "exp", "iat", "iss"], "verify_exp": now is None})
    except jwt.ExpiredSignatureError as e:
        raise SluiceError("unauthenticated", "token expired") from e
    except jwt.PyJWTError as e:
        raise SluiceError("unauthenticated", "invalid token") from e
    if now is not None and claims["exp"] < now:
        raise SluiceError("unauthenticated", "token expired")
    if not isinstance(claims["sub"], str) or not isinstance(claims["role"], str):
        raise SluiceError("unauthenticated", "invalid token")
    return Principal(claims["sub"], claims["role"])


def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD:
        raise SluiceError("bad_request", f"the password must be at least {MIN_PASSWORD} characters")
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, maxmem=64 * 1024 * 1024, dklen=32)
    return "$".join(["scrypt", str(_N), str(_R), str(_P), base64.b64encode(salt).decode(), base64.b64encode(h).decode()])


def check_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, h = stored.split("$")
        if scheme != "scrypt":
            return False
        got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                             maxmem=64 * 1024 * 1024, dklen=32)
        return hmac.compare_digest(got, base64.b64decode(h))
    except (ValueError, TypeError):
        return False


# Used when the email is unknown, so the time taken does not reveal whether the account exists.
_DUMMY = hash_password("not-a-real-password")
