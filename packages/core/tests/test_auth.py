import jwt
import pytest
from sluice_core.auth import check_password, hash_password, sign_token, verify_token
from sluice_core.errors import SluiceError

S = "a-signing-secret-of-at-least-32-bytes!!"


def code(fn):
    with pytest.raises(SluiceError) as e:
        fn()
    return e.value.code


def test_round_trip_and_expiry():
    t = sign_token(S, "u1", "researcher", ttl=60, now=1000)
    p = verify_token(S, t, now=1030)
    assert (p.user_id, p.role) == ("u1", "researcher")
    assert code(lambda: verify_token(S, t, now=1061)) == "unauthenticated"


def test_real_clock_expiry():
    assert code(lambda: verify_token(S, sign_token(S, "u", "admin", ttl=-5))) == "unauthenticated"


def test_wrong_secret_garbage_and_missing():
    t = sign_token(S, "u1", "admin")
    assert code(lambda: verify_token(S + "x", t)) == "unauthenticated"
    assert code(lambda: verify_token(S, "not.a.jwt")) == "unauthenticated"
    assert code(lambda: verify_token(S, None)) == "unauthenticated"


def test_algorithm_none_and_other_issuers_are_refused():
    claims = {"sub": "u", "role": "admin", "iss": "sluice", "iat": 1, "exp": 4_000_000_000}
    assert code(lambda: verify_token(S, jwt.encode(claims, None, algorithm="none"))) == "unauthenticated"
    assert code(lambda: verify_token(S, jwt.encode({**claims, "iss": "evil"}, S, algorithm="HS256"))) == "unauthenticated"
    assert code(lambda: verify_token(S, jwt.encode({k: v for k, v in claims.items() if k != "role"}, S, algorithm="HS256"))) == "unauthenticated"


def test_short_secret_cannot_sign():
    with pytest.raises(ValueError):
        sign_token("short", "u", "admin")


def test_password_hash():
    h = hash_password("correct horse battery")
    assert check_password("correct horse battery", h) and not check_password("wrong password!!", h)
    assert h != hash_password("correct horse battery")      # salted
    assert not check_password("x", "garbage")
    assert code(lambda: hash_password("short")) == "bad_request"
