from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any


class Forbidden(Exception):
    pass


@dataclass(frozen=True)
class Principal:
    subject: str
    groups: frozenset[str]
    claims: dict[str, Any]

    @property
    def is_admin(self) -> bool:
        return bool(self.groups.intersection({"Administrator", "Admin"}))


def principal_from_gateway_context(event: dict[str, Any], *, issuer: str = "", client_id: str = "", required_scope: str = "commerce/api", now: int | None = None) -> Principal:
    """Only API Gateway's JWT authorizer context is trusted; never request JSON claims."""
    auth = event.get("requestContext", {}).get("authorizer", {}).get("jwt", {}).get("claims", {})
    sub = auth.get("sub")
    if auth.get("token_use") != "access" or not isinstance(sub, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", sub):
        raise Forbidden("unauthorized")
    if issuer and auth.get("iss") != issuer:
        raise Forbidden("unauthorized")
    audience = auth.get("aud")
    client = auth.get("client_id")
    if client_id and client != client_id and (not isinstance(audience, str) or audience != client_id) and (not isinstance(audience, list) or client_id not in audience):
        raise Forbidden("unauthorized")
    try:
        expiry = int(auth.get("exp", 0))
        if expiry <= (now if now is not None else __import__("time").time()):
            raise Forbidden("unauthorized")
    except (TypeError, ValueError) as exc:
        raise Forbidden("unauthorized") from exc
    scopes = set(str(auth.get("scope", "")).split())
    if required_scope and required_scope not in scopes:
        raise Forbidden("unauthorized")
    groups_raw = auth.get("cognito:groups", "")
    if isinstance(groups_raw, list):
        groups = frozenset(str(g) for g in groups_raw)
    else:
        groups = frozenset(x.strip() for x in str(groups_raw).strip("[]").replace('"', "").split(",") if x.strip())
    if not groups.intersection({"Customer", "Admin", "Administrator"}):
        raise Forbidden("unauthorized")
    return Principal(subject=sub, groups=groups, claims={"token_use": auth.get("token_use"), "scopes": sorted(scopes)})


def owner_key(subject: str) -> str:
    """Stable pseudonymous tenant key; this is not an authorization secret."""
    return hashlib.sha256(("novamind-owner-v1:" + subject).encode()).hexdigest()


def redact(value: str, limit: int = 160) -> str:
    value = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[redacted-email]", value)
    value = re.sub(r"\+?\d[\d ()-]{7,}\d", "[redacted-number]", value)
    return value[:limit]
