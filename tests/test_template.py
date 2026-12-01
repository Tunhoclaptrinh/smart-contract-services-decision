"""The chassis behaviour every service shares: health, envelope, problem+json, RS256 tokens."""

import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict

from app import auth
from app.main import create_app


@pytest.fixture()
def keys(monkeypatch):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = (
        private.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )
    monkeypatch.setenv("JWT_PUBLIC_KEY", pem)
    monkeypatch.delenv("JWKS_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    auth.reset_keys()
    return private


def token(private, **claims):
    now = int(time.time())
    body = {
        "sub": "u1",
        "role": "FINANCE_APPROVER",
        "org": "B010",
        "iss": "sc-identity",
        "aud": "sc-web",
        "iat": now,
        "exp": now + 600,
        **claims,
    }
    return jwt.encode(body, private, algorithm="RS256", headers={"kid": "k1"})


def client():
    app = create_app()

    class Body(BaseModel):
        model_config = ConfigDict(extra="forbid")
        milestoneId: str
        amountVnd: int

    @app.post("/api/v1/_echo")
    def echo(body: Body):
        return {"ok": True}

    return TestClient(app)


def test_health_has_the_envelope_and_keeps_the_request_id(keys):
    res = client().get("/api/v1/health", headers={"x-request-id": "trace-12345678"})
    assert res.status_code == 200
    body = res.json()
    assert body["success"] is True and body["data"]["status"] == "ok"
    assert body["requestId"] == "trace-12345678"
    assert res.headers["x-request-id"] == "trace-12345678"


def test_no_token_is_a_401_problem(keys):
    res = client().get("/api/v1/whoami")
    assert res.status_code == 401
    assert res.headers["content-type"].startswith("application/problem+json")
    body = res.json()
    assert body["code"] == "AUTHENTICATION_REQUIRED"
    assert body["type"] == "urn:problem:authentication-required"
    assert body["traceId"] == body["requestId"]


def test_a_token_signed_by_identity_key_is_accepted(keys):
    res = client().get("/api/v1/whoami", headers={"authorization": f"Bearer {token(keys)}"})
    assert res.status_code == 200
    assert res.json()["data"] == {"id": "u1", "role": "FINANCE_APPROVER", "organizationId": "B010"}


def test_forged_expired_and_hs256_tokens_are_refused(keys):
    c = client()
    # An HMAC secret long enough not to warn; the algorithm itself must be refused.
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    hs = jwt.encode(
        {"sub": "u1", "role": "SYSTEM_ADMIN", "iss": "sc-identity", "aud": "sc-web"},
        "s" * 32,
        algorithm="HS256",
    )
    for bad in [token(other), token(keys, exp=int(time.time()) - 10), hs, "not-a-token"]:
        res = c.get("/api/v1/whoami", headers={"authorization": f"Bearer {bad}"})
        assert res.status_code == 401
        assert res.json()["code"] == "INVALID_SESSION"


def test_permissions_come_from_the_matrix(keys):
    assert "contracts:read" in auth.permissions_for("FINANCE_APPROVER")
    assert auth.permissions_for("NOBODY") == []


def test_an_unknown_key_id_fetches_the_jwks(keys, monkeypatch):
    rotated = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(rotated.public_key(), as_dict=True) | {"kid": "k2"}

    class Answer:
        def raise_for_status(self):
            return None

        def json(self):
            return {"success": True, "data": {"keys": [jwk]}}

    monkeypatch.delenv("JWT_PUBLIC_KEY")
    monkeypatch.setenv("JWKS_URL", "http://identity.test/api/v1/.well-known/jwks.json")

    def answer(url, timeout, headers=None):
        if url.endswith("/permissions/effective"):
            return httpx.Response(
                200,
                request=httpx.Request("GET", url),
                json={"data": {"version": 0, "maxScope": {"AUDITOR": "all"}, "modules": []}},
            )
        return Answer()

    monkeypatch.setattr(auth.httpx, "get", answer)
    auth.reset_keys()
    signed = jwt.encode(
        {
            "sub": "u2",
            "role": "AUDITOR",
            "iss": "sc-identity",
            "aud": "sc-web",
            "exp": int(time.time()) + 60,
        },
        rotated,
        algorithm="RS256",
        headers={"kid": "k2"},
    )
    res = client().get("/api/v1/whoami", headers={"authorization": f"Bearer {signed}"})
    assert res.status_code == 200
    assert res.json()["data"]["id"] == "u2"


def test_invalid_body_is_400_with_every_field(keys):
    res = client().post("/api/v1/_echo", json={"amountVnd": "x", "extra": 1})
    assert res.status_code == 400
    fields = {(e["field"], e["code"]) for e in res.json()["errors"]}
    assert ("milestoneId", "REQUIRED") in fields
    assert ("amountVnd", "INVALID_NUMBER") in fields
    assert ("extra", "UNKNOWN_FIELD") in fields


def test_unknown_route_is_a_404_problem(keys):
    res = client().get("/api/v1/nowhere")
    assert res.status_code == 404
    assert res.json()["code"] == "NOT_FOUND"
