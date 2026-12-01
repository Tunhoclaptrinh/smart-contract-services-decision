"""Access tokens: RS256, signed by identity, checked here with its public key only.

Keys come from JWT_PUBLIC_KEY (PEM) and/or JWKS_URL; an unknown key id makes us fetch the JWKS again
(at most every 30 s), so a rotated identity key is picked up without a restart. Same claims and
checks as the chassis' JwtAuthGuard. Use `Depends(actor)` for "signed in" and
`Depends(require("<resource>:<action>"))` for a permission of packages/contracts/permissions.json.
"""

import json
import time
from dataclasses import dataclass, replace
from pathlib import Path

import httpx
import jwt
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from fastapi import Depends, Request
from jwt.algorithms import RSAAlgorithm

from .config import settings
from .errors import Problem

ISSUER = "sc-identity"
AUDIENCE = "sc-web"

_keys: dict[str, object] = {}
_fetched_at = 0.0


def _load_matrix() -> dict[str, set[str]]:
    path = Path(__file__).resolve().parent.parent / "contracts" / "permissions.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    granted: dict[str, set[str]] = {}
    for module in data.get("modules", []):
        for permission in module.get("permissions", []):
            for role in permission.get("grants", {}):
                granted.setdefault(role, set()).add(permission["key"])
    return granted


_MATRIX = _load_matrix()


def permissions_for(role: str) -> list[str]:
    return sorted(_MATRIX.get(role, set()))


def reset_keys():
    """Forget cached keys (tests, key rotation)."""
    global _fetched_at
    _keys.clear()
    _fetched_at = 0.0


def _static_keys():
    pem = settings().jwt_public_key
    if pem and "static" not in _keys:
        _keys["static"] = load_pem_public_key(pem.encode())


def refresh_jwks(force: bool = False):
    global _fetched_at
    url = settings().jwks_url
    if not url or (not force and time.time() - _fetched_at < 30):
        return
    _fetched_at = time.time()
    try:
        res = httpx.get(url, timeout=2.0)
        res.raise_for_status()
        body = res.json()
        keys = body.get("keys") or (body.get("data") or {}).get("keys") or []
        for jwk in keys:
            if jwk.get("kty") == "RSA" and jwk.get("kid"):
                _keys[jwk["kid"]] = RSAAlgorithm.from_jwk(json.dumps(jwk))
    except (httpx.HTTPError, ValueError):
        pass  # identity unreachable: keep the keys we have


@dataclass(frozen=True)
class Actor:
    id: str
    email: str
    display_name: str
    role: str
    organization_id: str
    party_id: str | None
    permissions: tuple[str, ...]


def verify(token: str) -> Actor:
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise Problem(401, "INVALID_SESSION") from exc
    if header.get("alg") != "RS256":
        raise Problem(401, "INVALID_SESSION")
    _static_keys()
    kid = header.get("kid")
    if kid not in _keys:
        refresh_jwks()
    key = _keys.get(kid) or _keys.get("static")
    if key is None:
        raise Problem(401, "INVALID_SESSION")
    try:
        c = jwt.decode(token, key, algorithms=["RS256"], issuer=ISSUER, audience=AUDIENCE)
    except jwt.PyJWTError as exc:
        raise Problem(401, "INVALID_SESSION") from exc
    if not isinstance(c.get("sub"), str) or not isinstance(c.get("role"), str):
        raise Problem(401, "INVALID_SESSION")
    return Actor(
        id=c["sub"],
        email=c.get("email", ""),
        display_name=c.get("name", ""),
        role=c["role"],
        organization_id=c.get("org", ""),
        party_id=c.get("party"),
        permissions=tuple(permissions_for(c["role"])),
    )


def actor(request: Request) -> Actor:
    header = request.headers.get("authorization", "")
    if not header.startswith("Bearer "):
        raise Problem(401, "AUTHENTICATION_REQUIRED")
    who = verify(header[7:])
    # Use the same authority as the Node replicas, without trusting token grants.
    if settings().jwks_url:
        who = replace(who, permissions=runtime_permissions(who.role, header))
    request.state.actor = who
    return who


def runtime_permissions(role: str, authorization: str) -> tuple[str, ...]:
    """Read current grants for each request; an unavailable authority fails closed."""
    jwks_url = settings().jwks_url or ""
    url = jwks_url.rsplit("/", 2)[0] + "/permissions/effective"
    try:
        response = httpx.get(url, headers={"Authorization": authorization}, timeout=2.0)
        if response.status_code in (401, 403):
            raise Problem(response.status_code, "PERMISSION_DENIED")
        response.raise_for_status()
        matrix = response.json()["data"]
        version = matrix["version"]
        if not isinstance(version, int) or isinstance(version, bool) or version < 0:
            raise ValueError("Invalid matrix version")
        ceiling = matrix["maxScope"][role]
        if ceiling not in {"all", "org", "own", "assigned"}:
            raise ValueError("Invalid role ceiling")
        grants = []
        for module in matrix["modules"]:
            for permission in module["permissions"]:
                scope = permission["grants"].get(role)
                if scope is None:
                    continue
                if scope not in {"all", "org", "own", "assigned"}:
                    raise ValueError("Invalid scope")
                if scope != ceiling and not (
                    ceiling == "all" or (ceiling == "org" and scope != "all")
                ):
                    raise ValueError("Scope exceeds ceiling")
                key = permission["key"]
                if not isinstance(key, str):
                    raise ValueError("Invalid permission key")
                grants.append(key)
        return tuple(sorted(set(grants)))
    except (httpx.HTTPError, AttributeError, KeyError, TypeError, ValueError) as exc:
        raise Problem(503, "PERMISSIONS_UNAVAILABLE") from exc


def require(permission: str):
    def check(who: Actor = Depends(actor)) -> Actor:
        if permission not in who.permissions:
            raise Problem(403, "PERMISSION_DENIED")
        return who

    return check
