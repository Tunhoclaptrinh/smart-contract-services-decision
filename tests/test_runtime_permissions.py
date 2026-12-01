"""Runtime permission changes must reach decision without a process restart."""

import httpx
import pytest

from app import auth
from app.errors import Problem


def snapshot(scope="org", version=1):
    return {
        "data": {
            "version": version,
            "maxScope": {"FINANCE_APPROVER": "org"},
            "modules": [
                {
                    "key": "contracts",
                    "permissions": [
                        {
                            "key": "contracts:read",
                            "grants": ({"FINANCE_APPROVER": scope} if scope else {}),
                        }
                    ],
                }
            ],
        }
    }


def test_changes_and_reset_apply_on_the_next_read(monkeypatch):
    monkeypatch.setenv("JWKS_URL", "http://identity.test/api/v1/.well-known/jwks.json")
    current = snapshot()
    calls = []

    def get(url, headers, timeout):
        calls.append((url, headers, timeout))
        return httpx.Response(200, json=current, request=httpx.Request("GET", url))

    monkeypatch.setattr(auth.httpx, "get", get)
    assert auth.runtime_permissions("FINANCE_APPROVER", "Bearer test-token") == ("contracts:read",)
    current = snapshot(None, 2)
    assert auth.runtime_permissions("FINANCE_APPROVER", "Bearer test-token") == ()
    current = snapshot("org", 3)
    assert auth.runtime_permissions("FINANCE_APPROVER", "Bearer test-token") == ("contracts:read",)
    assert calls[0] == (
        "http://identity.test/api/v1/permissions/effective",
        {
            "Authorization": "Bearer test-token",
        },
        2.0,
    )


@pytest.mark.parametrize("body", [snapshot("all"), snapshot("none"), snapshot(version=-1), {}])
def test_invalid_snapshots_fail_closed(monkeypatch, body):
    monkeypatch.setattr(
        auth.httpx,
        "get",
        lambda *args, **kwargs: httpx.Response(
            200,
            json=body,
            request=httpx.Request("GET", "http://identity.test"),
        ),
    )
    with pytest.raises(Problem) as error:
        auth.runtime_permissions("FINANCE_APPROVER", "Bearer test-token")
    assert error.value.status == 503
    assert error.value.code == "PERMISSIONS_UNAVAILABLE"


def test_authority_timeout_never_falls_back_to_static_grants(monkeypatch):
    def timeout(*args, **kwargs):
        raise httpx.ReadTimeout("unavailable")

    monkeypatch.setattr(auth.httpx, "get", timeout)
    with pytest.raises(Problem, match="PERMISSIONS_UNAVAILABLE"):
        auth.runtime_permissions("FINANCE_APPROVER", "Bearer test-token")


@pytest.mark.parametrize("status", [401, 403])
def test_identity_rejections_are_preserved(monkeypatch, status):
    monkeypatch.setattr(auth.httpx, "get", lambda *args, **kwargs: httpx.Response(status))
    with pytest.raises(Problem) as error:
        auth.runtime_permissions("FINANCE_APPROVER", "Bearer test-token")
    assert error.value.status == status


def test_guard_reads_current_grants_for_every_request(monkeypatch):
    from fastapi import Depends
    from fastapi.testclient import TestClient

    from app.main import create_app

    monkeypatch.setenv("JWKS_URL", "http://identity.test/api/v1/.well-known/jwks.json")
    who = auth.Actor(
        "u1", "test@example.test", "Reviewer", "FINANCE_APPROVER", "B010", None, ("contracts:read",)
    )
    monkeypatch.setattr(auth, "verify", lambda token: who)
    current = snapshot()

    def get(url, headers, timeout):
        return httpx.Response(200, json=current, request=httpx.Request("GET", url))

    monkeypatch.setattr(auth.httpx, "get", get)
    app = create_app()

    read_contract = auth.require("contracts:read")

    @app.get("/api/v1/guarded")
    def guarded(actor=Depends(read_contract)):
        return {"id": actor.id}

    client = TestClient(app)
    headers = {"Authorization": "Bearer test-token"}
    assert client.get("/api/v1/guarded", headers=headers).status_code == 200
    current = snapshot(None, 2)
    denied = client.get("/api/v1/guarded", headers=headers)
    assert denied.status_code == 403
    assert denied.json()["code"] == "PERMISSION_DENIED"
    current = snapshot("org", 3)
    assert client.get("/api/v1/guarded", headers=headers).status_code == 200
