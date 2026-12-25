from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime

import jwt

from ci_hunter.github.client import (
    DEFAULT_BASE_URL,
    DEFAULT_TIMEOUT_SECONDS,
    github_headers,
)
from ci_hunter.github.http import request_with_retry

DEFAULT_JWT_TTL_SECONDS = 9 * 60
JWT_ISSUED_AT_SKEW_SECONDS = 60
TOKEN_REFRESH_MARGIN_SECONDS = 60


@dataclass(frozen=True)
class InstallationToken:
    token: str
    expires_at: str


class GitHubAppAuth:
    def __init__(
        self,
        *,
        app_id: str,
        installation_id: str,
        private_key_pem: str,
        base_url: str = DEFAULT_BASE_URL,
    ) -> None:
        self._app_id = app_id
        self._installation_id = installation_id
        self._private_key_pem = private_key_pem
        self._base_url = base_url.rstrip("/")
        self._cached: InstallationToken | None = None

    def get_installation_token(self) -> InstallationToken:
        """Return a valid installation token, reusing the cached one until it nears expiry."""
        if self._cached is not None and not _is_expiring(self._cached.expires_at):
            return self._cached
        self._cached = self._fetch_installation_token()
        return self._cached

    def _fetch_installation_token(self) -> InstallationToken:
        jwt_token = self._create_jwt()
        response = request_with_retry(
            "POST",
            f"{self._base_url}/app/installations/{self._installation_id}/access_tokens",
            headers=github_headers(jwt_token),
            timeout=DEFAULT_TIMEOUT_SECONDS,
        )
        payload = response.json()
        return InstallationToken(
            token=payload["token"],
            expires_at=payload["expires_at"],
        )

    def _create_jwt(self) -> str:
        now = int(time.time())
        payload = {
            # Allow clock skew between GitHub and the local system.
            "iat": now - JWT_ISSUED_AT_SKEW_SECONDS,
            "exp": now + DEFAULT_JWT_TTL_SECONDS,
            "iss": self._app_id,
        }
        return jwt.encode(payload, self._private_key_pem, algorithm="RS256")


def _is_expiring(expires_at: str) -> bool:
    try:
        expiry = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    except ValueError:
        return True
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=UTC)
    remaining = (expiry - datetime.now(UTC)).total_seconds()
    return remaining <= TOKEN_REFRESH_MARGIN_SECONDS
