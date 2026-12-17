import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hmac import compare_digest

import jwt
from prometheus_client import Counter


ISSUER = "vin-day28"
READERS = frozenset({"viewer", "analyst", "admin"})
WRITERS = frozenset({"analyst", "admin"})
ROLES = READERS | {"research"}
TOOL_ROLES = {
    "describe_dataset": ROLES,
    "read_crm": READERS,
    "read_erp": WRITERS,
    "query_gold": READERS,
    "get_lineage": READERS,
    "search_documents": ROLES,
    "get_document": ROLES,
    "create_credit_request": WRITERS,
    "run_python": READERS,
    "ask_research_agent": WRITERS,
}
DOCUMENT_ROLES = {
    "viewer": ["viewer"],
    "analyst": ["viewer", "analyst"],
    "admin": ["viewer", "analyst", "admin"],
    "research": ["viewer"],
}
DENIED = Counter("day28_agent_tool_denied_total", "Tool permission denials", ("tool", "role"))


@dataclass(frozen=True)
class Claims:
    sub: str
    role: str


def equal(left, right):
    return compare_digest(left.encode(), right.encode())


def issue(sub, role, ttl=3600):
    if role not in ROLES or not sub or ttl <= 0:
        raise ValueError("Invalid token claims")
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {"iss": ISSUER, "sub": sub, "role": role, "iat": now, "exp": now + timedelta(seconds=ttl)},
        os.environ["JWT_SECRET"], algorithm="HS256",
    )


def verify(authorization):
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise jwt.InvalidTokenError("Missing bearer token")
    claims = jwt.decode(
        token, os.environ["JWT_SECRET"], algorithms=["HS256"], issuer=ISSUER,
        options={"require": ["sub", "role", "iat", "exp", "iss"]},
    )
    if not isinstance(claims["role"], str) or claims["role"] not in ROLES or not claims["sub"]:
        raise jwt.InvalidTokenError("Invalid subject or role")
    return Claims(claims["sub"], claims["role"])


def allowed(tool, claims):
    if claims.role in TOOL_ROLES[tool]:
        return True
    DENIED.labels(tool, claims.role).inc()
    return False
