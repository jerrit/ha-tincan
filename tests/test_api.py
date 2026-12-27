"""Tests for the Tin Can API client."""

from __future__ import annotations

import time

import pytest

from custom_components.tincan.api import (
    TinCanApiClient,
    TinCanAuthError,
    TinCanTokens,
    parse_expiry,
)


class FakeResponse:
    def __init__(self, status, payload):
        self.status = status
        self._payload = payload

    async def json(self, content_type=None):
        return self._payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class FakeTinCan:
    """Tiny fake of the Tin Can cloud, used as an aiohttp session."""

    def __init__(self) -> None:
        self.valid_access = {"access-0"}
        self.valid_refresh = "refresh-0"
        self.refresh_calls = 0
        self.login_calls = 0
        self.requests: list[tuple[str, str, dict, object, dict | None]] = []
        self.counter = 0
        self.refresh_status = 200
        self.login_status = 200
        self.reject_all_access = False
        self.base = "https://api.tincan.com"

    def _issue(self):
        self.counter += 1
        access = f"access-{self.counter}"
        refresh = f"refresh-{self.counter}"
        self.valid_access = {access}
        self.valid_refresh = refresh
        return {
            "data": {
                "token": access,
                "token_expires": int(time.time()) + 3600,
                "refresh_token": refresh,
                "refresh_token_expires": int(time.time()) + 30 * 86400,
            }
        }

    def request(self, method, url, headers=None, json=None, params=None, timeout=None):
        from urllib.parse import urlparse

        path = urlparse(url).path
        headers = dict(headers or {})
        self.requests.append((method, path, headers, json, params))
        return FakeResponse(*self._handle(method, path, headers, json))

    async def close(self):
        return None

    def _handle(self, method, path, headers, body):
        if path == "/identity/auth/login":
            self.login_calls += 1
            if self.login_status != 200:
                return self.login_status, {"message": "bad"}
            return 200, self._issue()
        if path == "/identity/auth/refresh":
            self.refresh_calls += 1
            if self.refresh_status != 200:
                return self.refresh_status, {"message": "expired"}
            if (body or {}).get("refresh_token") != self.valid_refresh:
                return 401, {"message": "Invalid refresh token"}
            payload = self._issue()
            if self.reject_all_access:
                self.valid_access = set()
            return 200, payload
        token = headers.get("Authorization", "").removeprefix("Bearer ")
        if token not in self.valid_access:
            return 401, {"message": "Invalid or expired token"}
        if path == "/subscriptions":
            return 200, {"data": [{"subscription_id": "sub-1"}]}
        if path.endswith("/devices"):
            return 200, {"data": [{"device_id": "d1", "telemetry": {}}]}
        if path.endswith("/contacts/v2"):
            return 200, {"data": {"contacts": [{"id": 1}], "count": 1}}
        if path.endswith("/time-conditions"):
            return 200, {"data": {"time_conditions": [{"type": "1"}], "count": 1}}
        if path.endswith("/cdrs"):
            return 200, {
                "data": {"records": [{"call_id": "c1"}], "total": 1, "page": 1}
            }
        if path.endswith("/availability"):
            return 200, {"data": {"availability": True, "until": None}}
        return 200, {"data": {"ok": True, "path": path}}


@pytest.fixture
def fake():
    return FakeTinCan()


async def _client(fake, tokens=None, cb=None):
    session = fake
    client = TinCanApiClient(
        session,
        "device-uuid",
        tokens=tokens,
        on_token_update=cb,
        api_base_url=fake.base,
        auth_base_url="https://api.tincan.com/identity",
    )
    return session, client


def _tokens(access="access-0", refresh="refresh-0", expires=None):
    return TinCanTokens(
        token=access,
        refresh_token=refresh,
        token_expires=expires if expires is not None else int(time.time()) + 3600,
        refresh_token_expires=int(time.time()) + 86400,
    )


async def test_login_sends_expected_body_and_headers(fake):
    session, client = await _client(fake)
    try:
        tokens = await client.login("me@example.com", "pw")
    finally:
        await session.close()
    assert tokens.token == "access-1"
    _, _, headers, body, _ = fake.requests[0]
    assert body == {
        "email": "me@example.com",
        "password": "pw",
        "device": "device-uuid",
    }
    assert headers["X-App-Version"] == "3.1.6"
    assert headers["X-App-Platform"] == "android"
    assert headers["Accept"] == "application/json"


async def test_login_bad_credentials(fake):
    fake.login_status = 401
    session, client = await _client(fake)
    try:
        with pytest.raises(TinCanAuthError):
            await client.login("me@example.com", "wrong")
    finally:
        await session.close()


async def test_refresh_rotation_invokes_callback(fake):
    updates = []

    async def cb(tokens):
        updates.append(tokens.as_dict())

    session, client = await _client(fake, _tokens(), cb)
    try:
        new = await client.refresh()
    finally:
        await session.close()
    assert new.refresh_token == "refresh-1"
    assert new.refresh_token != "refresh-0"
    assert len(updates) == 1
    assert updates[0]["refresh_token"] == "refresh-1"
    assert updates[0]["token"] == "access-1"
    _, _, _, body, _ = fake.requests[0]
    assert body == {"refresh_token": "refresh-0", "device": "device-uuid"}


async def test_401_refreshes_once_and_retries(fake):
    updates = []
    fake.valid_access = set()  # stored access token is rejected
    session, client = await _client(
        fake, _tokens(), lambda t: updates.append(t.refresh_token)
    )
    try:
        user = await client.get_user()
    finally:
        await session.close()
    assert user["ok"] is True
    assert fake.refresh_calls == 1
    assert updates == ["refresh-1"]
    gets = [r for r in fake.requests if r[0] == "GET"]
    assert len(gets) == 2
    assert gets[-1][2]["Authorization"] == "Bearer access-1"


async def test_401_after_refresh_raises_auth_error(fake):
    fake.valid_access = set()

    # Refresh succeeds but the server keeps rejecting the new token.
    original_issue = fake._issue

    def issue_but_invalidate():
        payload = original_issue()
        fake.valid_access = set()
        return payload

    fake._issue = issue_but_invalidate
    session, client = await _client(fake, _tokens())
    try:
        with pytest.raises(TinCanAuthError):
            await client.get_user()
    finally:
        await session.close()
    assert fake.refresh_calls == 1


async def test_refresh_failure_raises_auth_error(fake):
    fake.valid_access = set()
    fake.refresh_status = 401
    session, client = await _client(fake, _tokens())
    try:
        with pytest.raises(TinCanAuthError):
            await client.get_subscriptions()
    finally:
        await session.close()


async def test_proactive_refresh_when_expiring(fake):
    session, client = await _client(fake, _tokens(expires=int(time.time()) + 30))
    try:
        await client.get_user()
    finally:
        await session.close()
    assert fake.refresh_calls == 1
    get = next(r for r in fake.requests if r[0] == "GET")
    assert get[2]["Authorization"] == "Bearer access-1"


async def test_read_methods_unwrap(fake):
    session, client = await _client(fake, _tokens())
    try:
        assert (await client.get_subscriptions())[0]["subscription_id"] == "sub-1"
        assert (await client.get_devices("sub-1"))[0]["device_id"] == "d1"
        assert (await client.get_contacts("sub-1"))[0]["id"] == 1
        assert (await client.get_time_conditions("sub-1"))[0]["type"] == "1"
        assert (await client.get_availability("sub-1"))["availability"] is True
        cdrs = await client.get_cdrs("sub-1", page=1, limit=20)
        assert cdrs["records"][0]["call_id"] == "c1"
        assert (await client.get_subscription("sub-1"))["ok"] is True
    finally:
        await session.close()
    cdr_req = [r for r in fake.requests if r[1].endswith("/cdrs")]
    assert cdr_req


async def test_write_payloads(fake):
    from datetime import UTC, datetime

    session, client = await _client(fake, _tokens())
    try:
        await client.set_dnd("sub-1", True, datetime(2026, 12, 28, 6, 0, tzinfo=UTC))
        await client.set_dnd("sub-1", False)
        await client.set_dnd("sub-1", True)
        await client.approve_contact("sub-1", "42")
        await client.deny_contact("sub-1", "42")
    finally:
        await session.close()
    writes = [
        r for r in fake.requests if r[0] in ("PATCH", "POST") and r[1] != "refresh"
    ]
    assert writes[0][0] == "PATCH" and writes[0][1] == "/subscription/sub-1"
    assert writes[0][3] == {
        "dnd_enabled": True,
        "dnd_until": "2026-12-28T06:00:00.000Z",
    }
    assert writes[1][3] == {"dnd_enabled": False, "dnd_until": ""}
    assert writes[2][3] == {"dnd_enabled": True, "dnd_until": None}
    assert (
        writes[3][0] == "POST"
        and writes[3][1] == "/subscription/sub-1/contact/42/approve"
    )
    assert writes[3][3] == {}
    assert writes[4][1] == "/subscription/sub-1/contact/42/deny"
    assert writes[4][3] == {}


def test_parse_expiry():
    assert parse_expiry(1798391407) == 1798391407
    assert parse_expiry("1798391407") == 1798391407
    assert parse_expiry(1798391407000) == 1798391407
    assert parse_expiry("2026-12-27T16:00:00Z") == 1798387200
    assert parse_expiry(None) is None
    assert parse_expiry("garbage") is None
