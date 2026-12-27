"""Async client for the Tin Can cloud API.

Endpoints and payload shapes were verified against the Tin Can Android app
(3.1.6) and live read-only requests:

* POST {AUTH}/auth/login    {email, password, device}
* POST {AUTH}/auth/refresh  {refresh_token, device}   (refresh token rotates!)
* PATCH /subscription/{id}  {dnd_enabled, dnd_until}
* POST  /subscription/{id}/contact/{contact_id}/approve   body {}
* POST  /subscription/{id}/contact/{contact_id}/deny      body {}
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import aiohttp

from .const import (
    API_BASE_URL,
    APP_PLATFORM,
    APP_VERSION,
    AUTH_BASE_URL,
    REQUEST_TIMEOUT,
    TOKEN_REFRESH_MARGIN,
)

_LOGGER = logging.getLogger(__name__)


class TinCanError(Exception):
    """Base error for the Tin Can API."""


class TinCanAuthError(TinCanError):
    """Authentication failed (bad credentials or expired/revoked tokens)."""


class TinCanConnectionError(TinCanError):
    """The Tin Can cloud could not be reached."""


class TinCanApiError(TinCanError):
    """The Tin Can cloud returned an unexpected error."""

    def __init__(self, message: str, status: int | None = None) -> None:
        """Initialize the error."""
        super().__init__(message)
        self.status = status


@dataclass(slots=True)
class TinCanTokens:
    """Token set returned by login/refresh."""

    token: str
    refresh_token: str
    token_expires: int | float | str | None = None
    refresh_token_expires: int | float | str | None = None

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable dict."""
        return {
            "token": self.token,
            "refresh_token": self.refresh_token,
            "token_expires": self.token_expires,
            "refresh_token_expires": self.refresh_token_expires,
        }


TokenUpdateCallback = Callable[[TinCanTokens], Awaitable[None] | None]


def parse_expiry(value: Any) -> float | None:
    """Return an expiry as a unix timestamp (seconds), or None if unknown.

    The live API returns unix seconds as ints; ISO-8601 strings and
    millisecond timestamps are accepted defensively.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        ts = float(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            ts = float(text)
        except ValueError:
            try:
                dt = datetime.fromisoformat(text)
            except ValueError:
                return None
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            return dt.timestamp()
    else:
        return None
    if ts > 1e12:  # milliseconds
        ts /= 1000.0
    return ts


def _tokens_from_payload(payload: Any) -> TinCanTokens:
    data = payload.get("data") if isinstance(payload, dict) else None
    if (
        not isinstance(data, dict)
        or not data.get("token")
        or not data.get("refresh_token")
    ):
        raise TinCanAuthError("Authentication response did not contain tokens")
    return TinCanTokens(
        token=str(data["token"]),
        refresh_token=str(data["refresh_token"]),
        token_expires=data.get("token_expires"),
        refresh_token_expires=data.get("refresh_token_expires"),
    )


def _unwrap(payload: Any) -> Any:
    """Return the ``data`` member of a Tin Can envelope, if present."""
    if isinstance(payload, dict) and "data" in payload:
        return payload["data"]
    return payload


class TinCanApiClient:
    """Minimal async client for the Tin Can cloud."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        device_id: str,
        *,
        tokens: TinCanTokens | None = None,
        on_token_update: TokenUpdateCallback | None = None,
        api_base_url: str = API_BASE_URL,
        auth_base_url: str = AUTH_BASE_URL,
        timeout: float = REQUEST_TIMEOUT,
    ) -> None:
        """Initialize the client.

        ``device_id`` must be a stable UUID per Home Assistant install; the
        refresh token is bound to it.
        ``on_token_update`` is called (and awaited if it returns an awaitable)
        whenever new tokens are issued, so the rotated refresh token can be
        persisted immediately.
        """
        self._session = session
        self._device_id = device_id
        self._tokens = tokens
        self._on_token_update = on_token_update
        self._api_base = api_base_url.rstrip("/")
        self._auth_base = auth_base_url.rstrip("/")
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._refresh_lock = asyncio.Lock()

    # ------------------------------------------------------------------ props
    @property
    def tokens(self) -> TinCanTokens | None:
        """Return the current tokens."""
        return self._tokens

    @property
    def device_id(self) -> str:
        """Return the device id used for auth."""
        return self._device_id

    # ---------------------------------------------------------------- headers
    @staticmethod
    def _base_headers() -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-App-Version": APP_VERSION,
            "X-App-Platform": APP_PLATFORM,
        }

    # ------------------------------------------------------------------- http
    async def _send(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        json_body: Any = None,
        params: dict[str, Any] | None = None,
    ) -> tuple[int, Any]:
        try:
            async with self._session.request(
                method,
                url,
                headers=headers,
                json=json_body,
                params=params,
                timeout=self._timeout,
            ) as resp:
                status = resp.status
                try:
                    payload = await resp.json(content_type=None)
                except (ValueError, aiohttp.ContentTypeError):
                    payload = None
                return status, payload
        except TimeoutError as err:
            raise TinCanConnectionError(
                f"Timeout calling Tin Can ({method} {url})"
            ) from err
        except aiohttp.ClientError as err:
            raise TinCanConnectionError(f"Error connecting to Tin Can: {err}") from err

    # ------------------------------------------------------------------- auth
    async def _store_tokens(self, tokens: TinCanTokens) -> None:
        self._tokens = tokens
        if self._on_token_update is not None:
            result = self._on_token_update(tokens)
            if inspect.isawaitable(result):
                await result

    async def login(self, email: str, password: str) -> TinCanTokens:
        """Log in with email/password and store the returned tokens."""
        status, payload = await self._send(
            "POST",
            f"{self._auth_base}/auth/login",
            headers=self._base_headers(),
            json_body={"email": email, "password": password, "device": self._device_id},
        )
        if status in (400, 401, 403, 404, 422):
            raise TinCanAuthError(f"Login failed (HTTP {status})")
        if status >= 400:
            raise TinCanApiError(f"Login failed (HTTP {status})", status)
        tokens = _tokens_from_payload(payload)
        await self._store_tokens(tokens)
        return tokens

    async def refresh(self) -> TinCanTokens:
        """Refresh the access token. The refresh token rotates on every call."""
        if self._tokens is None or not self._tokens.refresh_token:
            raise TinCanAuthError("No refresh token available")
        used_refresh = self._tokens.refresh_token
        status, payload = await self._send(
            "POST",
            f"{self._auth_base}/auth/refresh",
            headers=self._base_headers(),
            json_body={"refresh_token": used_refresh, "device": self._device_id},
        )
        if status in (400, 401, 403, 404, 422):
            raise TinCanAuthError(f"Token refresh failed (HTTP {status})")
        if status >= 400:
            raise TinCanApiError(f"Token refresh failed (HTTP {status})", status)
        tokens = _tokens_from_payload(payload)
        await self._store_tokens(tokens)
        _LOGGER.debug("Tin Can tokens refreshed")
        return tokens

    def _access_token_expiring(self) -> bool:
        if self._tokens is None:
            return True
        exp = parse_expiry(self._tokens.token_expires)
        if exp is None:
            return False
        return time.time() >= exp - TOKEN_REFRESH_MARGIN

    async def _ensure_token(self) -> None:
        if self._tokens is None:
            raise TinCanAuthError("Not authenticated")
        if not self._access_token_expiring():
            return
        async with self._refresh_lock:
            # Another waiter may have refreshed while we waited for the lock.
            if self._access_token_expiring():
                await self.refresh()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        """Perform an authenticated request, refreshing once on 401."""
        await self._ensure_token()
        url = f"{self._api_base}{path}"

        def _headers() -> dict[str, str]:
            assert self._tokens is not None
            headers = self._base_headers()
            headers["Authorization"] = f"Bearer {self._tokens.token}"
            return headers

        token_used = self._tokens.token if self._tokens else None
        status, payload = await self._send(
            method, url, headers=_headers(), json_body=json_body, params=params
        )
        if status == 401:
            async with self._refresh_lock:
                # Only refresh if nobody else refreshed since our attempt.
                if self._tokens is not None and self._tokens.token == token_used:
                    await self.refresh()
            status, payload = await self._send(
                method, url, headers=_headers(), json_body=json_body, params=params
            )
            if status == 401:
                raise TinCanAuthError("Authentication rejected after token refresh")
        if status in (403,) and _looks_like_auth_error(payload):
            raise TinCanAuthError(f"Authentication rejected (HTTP {status})")
        if status >= 400:
            raise TinCanApiError(
                f"Tin Can API error (HTTP {status}) for {method} {path}", status
            )
        return _unwrap(payload)

    # ------------------------------------------------------------------ reads
    async def get_user(self) -> dict[str, Any]:
        """Return the account user profile."""
        data = await self._request("GET", "/user")
        return data if isinstance(data, dict) else {}

    async def get_subscriptions(self) -> list[dict[str, Any]]:
        """Return all subscriptions (phone lines) on the account."""
        data = await self._request("GET", "/subscriptions")
        if isinstance(data, dict):
            data = data.get("subscriptions", [])
        return (
            [s for s in data if isinstance(s, dict)] if isinstance(data, list) else []
        )

    async def get_subscription(self, sub_id: str) -> dict[str, Any]:
        """Return one subscription."""
        data = await self._request("GET", f"/subscription/{sub_id}")
        return data if isinstance(data, dict) else {}

    async def get_devices(self, sub_id: str) -> list[dict[str, Any]]:
        """Return devices (with telemetry) for a subscription."""
        data = await self._request("GET", f"/subscription/{sub_id}/devices")
        if isinstance(data, dict):
            data = data.get("devices", [])
        return (
            [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []
        )

    async def get_availability(self, sub_id: str) -> dict[str, Any]:
        """Return current availability ({availability, until})."""
        data = await self._request("GET", f"/subscription/{sub_id}/availability")
        return data if isinstance(data, dict) else {}

    async def get_time_conditions(self, sub_id: str) -> list[dict[str, Any]]:
        """Return the call-hours time conditions."""
        data = await self._request("GET", f"/subscription/{sub_id}/time-conditions")
        if isinstance(data, dict):
            data = data.get("time_conditions", [])
        return (
            [t for t in data if isinstance(t, dict)] if isinstance(data, list) else []
        )

    async def get_contacts(self, sub_id: str) -> list[dict[str, Any]]:
        """Return contacts for a subscription."""
        data = await self._request("GET", f"/subscription/{sub_id}/contacts/v2")
        if isinstance(data, dict):
            data = data.get("contacts", [])
        return (
            [c for c in data if isinstance(c, dict)] if isinstance(data, list) else []
        )

    async def get_cdrs(
        self, sub_id: str, page: int = 1, limit: int = 20
    ) -> dict[str, Any]:
        """Return a page of call detail records (newest first).

        Returns the ``data`` object: {records, total, page, totalPages, limit}.
        """
        data = await self._request(
            "GET",
            f"/subscription/{sub_id}/cdrs",
            params={
                "page": page,
                "limit": limit,
                "sort_by": "start_time",
                "order": "desc",
            },
        )
        if isinstance(data, list):
            return {"records": data, "total": len(data), "page": page}
        if not isinstance(data, dict):
            return {"records": []}
        data.setdefault("records", [])
        return data

    # ----------------------------------------------------------------- writes
    async def set_dnd(
        self, sub_id: str, enabled: bool, until: datetime | str | None = None
    ) -> dict[str, Any]:
        """Enable or disable quiet mode (DND).

        Body (from the app's ``UpdateDndRequestDto.toJson``):
        ``{"dnd_enabled": bool, "dnd_until": <UTC ISO-8601 string>}``.
        The app sends ``""`` for ``dnd_until`` when turning DND off, and a UTC
        ISO-8601 timestamp when turning it on for a period.
        """
        if not enabled:
            until_value: str | None = ""
        elif until is None:
            until_value = None
        elif isinstance(until, datetime):
            dt = until if until.tzinfo is not None else until.replace(tzinfo=UTC)
            until_value = (
                dt.astimezone(UTC)
                .isoformat(timespec="milliseconds")
                .replace("+00:00", "Z")
            )
        else:
            until_value = str(until)
        data = await self._request(
            "PATCH",
            f"/subscription/{sub_id}",
            json_body={"dnd_enabled": bool(enabled), "dnd_until": until_value},
        )
        return data if isinstance(data, dict) else {}

    async def approve_contact(self, sub_id: str, contact_id: str) -> Any:
        """Approve a pending contact request (POST with empty JSON body)."""
        return await self._request(
            "POST", f"/subscription/{sub_id}/contact/{contact_id}/approve", json_body={}
        )

    async def deny_contact(self, sub_id: str, contact_id: str) -> Any:
        """Deny a pending contact request (POST with empty JSON body)."""
        return await self._request(
            "POST", f"/subscription/{sub_id}/contact/{contact_id}/deny", json_body={}
        )


def _looks_like_auth_error(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    text = str(payload.get("message") or payload.get("error") or "").lower()
    return "token" in text or "auth" in text
