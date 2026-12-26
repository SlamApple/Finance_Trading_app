"""Authentication (static bearer tokens with roles) and an in-memory rate limiter."""

from __future__ import annotations

import hashlib
import secrets
import time
from collections import defaultdict, deque
from collections.abc import Callable
from enum import IntEnum
from typing import Any

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from trading_platform.config import Settings
from trading_platform.domain import Mode

MIN_TOKEN_LENGTH = 24
MAX_TOKEN_LENGTH = 128
PBKDF2_ITERATIONS = 200_000
# Open TEST mode only serves requests that carry this header. A browser cannot add it to a
# cross-origin request without a CORS preflight, which the API refuses (no CSRF from other sites).
CLIENT_HEADER = "X-TP-Client"
CLIENT_VALUE = "dashboard"
_LOOPBACK = {"127.0.0.1", "::1"}
_bearer = HTTPBearer(auto_error=False)


class Role(IntEnum):
    VIEWER = 1  # read only
    OPERATOR = 2  # run simulations, backtests, change settings, trigger the kill switch
    ADMIN = 3  # change capital, release the kill switch, switch the mode


def hash_token(token: str) -> dict[str, str | int]:
    """PBKDF2 record for a token; the plain token is never stored."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", token.encode(), salt, PBKDF2_ITERATIONS)
    return {"salt": salt.hex(), "hash": digest.hex(), "iterations": PBKDF2_ITERATIONS}


def verify_token(token: str, record: dict[str, Any]) -> bool:
    salt = bytes.fromhex(record["salt"])
    digest = hashlib.pbkdf2_hmac("sha256", token.encode(), salt, int(record["iterations"]))
    return secrets.compare_digest(digest, bytes.fromhex(record["hash"]))


class Authenticator:
    def __init__(self, settings: Settings) -> None:
        self._tokens: list[tuple[Role, bytes]] = []
        # Admin token chosen in the dashboard (stored as a hash); set by create_app.
        self.stored_admin: Callable[[], dict[str, Any] | None] = lambda: None
        for role, secret in (
            (Role.VIEWER, settings.viewer_token),
            (Role.OPERATOR, settings.operator_token),
            (Role.ADMIN, settings.admin_token),
        ):
            if secret is None:
                continue
            value = secret.get_secret_value()
            if len(value) < MIN_TOKEN_LENGTH:
                raise ValueError(
                    f"the {role.name.lower()} token must be at least {MIN_TOKEN_LENGTH} characters"
                )
            self._tokens.append((role, value.encode()))

    @property
    def configured(self) -> bool:
        return bool(self._tokens)

    def role_for(self, token: str | None) -> Role | None:
        if not token:
            return None
        candidate = token.encode()
        found: Role | None = None
        for role, expected in self._tokens:  # no early exit: constant work per request
            if secrets.compare_digest(candidate, expected) and (found is None or role > found):
                found = role
        if found is None and MIN_TOKEN_LENGTH <= len(token) <= MAX_TOKEN_LENGTH:
            record = self.stored_admin()
            if record and verify_token(token, record):
                found = Role.ADMIN
        return found


def _open_test_access(request: Request) -> bool:
    """Tokenless access: opt-in, loopback client, dashboard header and the mode must be TEST."""
    st = request.app.state.st
    return (
        st.settings.open_test_mode
        and request.client is not None
        and request.client.host in _LOOPBACK
        and request.headers.get(CLIENT_HEADER) == CLIENT_VALUE
        and st.config()["mode"] == Mode.TEST.value
    )


def require(minimum: Role) -> Callable[..., Role]:
    def dependency(
        request: Request, creds: HTTPAuthorizationCredentials | None = Depends(_bearer)
    ) -> Role:
        auth: Authenticator = request.app.state.auth
        role = auth.role_for(creds.credentials if creds else None)
        if role is None and creds is None and _open_test_access(request):
            role = Role.OPERATOR
        if role is None:
            raise HTTPException(status_code=401, detail="authentication required")
        if role < minimum:
            raise HTTPException(status_code=403, detail="insufficient permissions")
        return role

    return dependency


class RateLimiter:
    """Sliding one-minute window per client address."""

    def __init__(self, per_minute: int) -> None:
        self.per_minute = per_minute
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        hits = self._hits[key]
        while hits and now - hits[0] >= 60:
            hits.popleft()
        if len(hits) >= self.per_minute:
            return False
        hits.append(now)
        return True
