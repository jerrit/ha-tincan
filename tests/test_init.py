"""End-to-end setup tests with a mocked Tin Can client."""

from __future__ import annotations

import time
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tincan.api import TinCanTokens
from custom_components.tincan.const import DOMAIN, EVENT_TINCAN_CALL

TODAY = dt_util.utcnow().isoformat().replace("+00:00", "Z")

CDR_OLD = {
    "call_id": "old-1",
    "start_time": "2026-12-20T15:00:00.000Z",
    "status": "completed",
    "call_type": "incoming",
    "duration": 30,
    "from_name": "Grandma",
    "from_number": "+15555550101",
    "other_party_is_tincan": True,
}
CDR_NEW = {
    "call_id": "new-1",
    "start_time": TODAY,
    "status": "missed",
    "call_type": "missed",
    "duration": 0,
    "from_name": "Dad",
    "from_number": "+15555550102",
    "other_party_is_tincan": False,
}


def _client_mock(cdr_pages):
    client = AsyncMock()
    client.get_subscription.return_value = {
        "subscription_id": "sub-1",
        "dnd_enabled": False,
        "phone_number": "+15555550100",
    }
    client.get_devices.return_value = [
        {
            "device_id": "d1",
            "name": "Kids Phone",
            "device_type": "TINCAN",
            "device_status": "online",
            "telemetry": {
                "online": True,
                "sip_status": "ok",
                "wifi_rssi": -40,
                "firmware_version": "1.7.7",
                "hardware_revision": 3,
            },
        }
    ]
    client.get_availability.return_value = {"availability": True, "until": None}
    client.get_time_conditions.return_value = [{"type": "1", "active": True}]
    client.get_contacts.return_value = [
        {"id": "c1", "name": "Mom", "status": "approved", "contact_numbers": []},
        {"id": "c2", "name": "New Friend", "status": "pending", "contact_numbers": []},
    ]
    client.get_user.return_value = {"time_zone": "America/Chicago"}
    pages = list(cdr_pages)

    async def get_cdrs(sub_id, page=1, limit=20):
        records = pages.pop(0) if len(pages) > 1 else pages[0]
        return {"records": records, "total": len(records)}

    client.get_cdrs.side_effect = get_cdrs
    client.set_dnd.return_value = {}
    client.approve_contact.return_value = {}
    client.deny_contact.return_value = {}
    return client


def _entry():
    return MockConfigEntry(
        domain=DOMAIN,
        title="Tin Can",
        unique_id="sub-1",
        data={
            "email": "me@example.com",
            "device_id": "dev-1",
            "subscription_id": "sub-1",
            "token": "access",
            "token_expires": int(time.time()) + 3600,
            "refresh_token": "refresh",
            "refresh_token_expires": int(time.time()) + 86400,
        },
    )


async def test_setup_entities_events_and_services(hass):
    entry = _entry()
    entry.add_to_hass(hass)
    client = _client_mock([[CDR_OLD], [CDR_NEW, CDR_OLD]])
    events = []
    hass.bus.async_listen(EVENT_TINCAN_CALL, lambda e: events.append(dict(e.data)))

    with patch("custom_components.tincan.TinCanApiClient", return_value=client) as cls:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED

        ids = sorted(hass.states.async_entity_ids())
        assert len(ids) == 24, ids

        def state_of(suffix):
            match = [s for s in hass.states.async_all() if s.entity_id.endswith(suffix)]
            assert len(match) == 1, (suffix, ids)
            return match[0]

        assert state_of("_last_caller").state == "Grandma"
        assert state_of("_last_call_status").state == "completed"
        assert state_of("_missed_calls_today").state == "0"
        assert state_of("_pending_contact_requests").state == "1"
        assert state_of("_pending_contact_requests").attributes["pending"] == [
            {"contact_id": "c2", "name": "New Friend"}
        ]
        assert state_of("_availability").state == "available"
        assert state_of("_sip_status").state == "ok"
        assert state_of("_wi_fi_signal").state == "-40"
        assert state_of("_firmware_version").state == "1.7.7"
        assert state_of("_device_online").state == "on"
        assert state_of("_quiet_mode_active").state == "off"
        assert state_of("_call_hours_active").state == "on"
        assert state_of("_quiet_mode").state == "off"
        assert events == []

        # Next call-history poll sees a new missed call.
        await entry.runtime_data.cdr.async_refresh()
        await hass.async_block_till_done()
        assert [e["call_id"] for e in events] == ["new-1"]
        assert events[0]["display_caller"] == "Dad"
        assert events[0]["device_id"]
        assert state_of("_last_caller").state == "Dad"
        assert state_of("_missed_calls_today").state == "1"

        # Switch on -> PATCH with dnd_enabled true.
        await hass.services.async_call(
            "switch",
            "turn_on",
            {"entity_id": state_of("_quiet_mode").entity_id},
            blocking=True,
        )
        client.set_dnd.assert_awaited_with("sub-1", True)

        # Buttons.
        await hass.services.async_call(
            "button",
            "press",
            {"entity_id": state_of("_quiet_mode_30_min").entity_id},
            blocking=True,
        )
        args = client.set_dnd.await_args.args
        assert args[0] == "sub-1" and args[1] is True
        delta = (args[2] - dt_util.utcnow()).total_seconds()
        assert 29 * 60 < delta <= 30 * 60 + 5

        await hass.services.async_call(
            "button",
            "press",
            {"entity_id": state_of("_quiet_mode_until_tomorrow").entity_id},
            blocking=True,
        )
        until = client.set_dnd.await_args.args[2]
        local = dt_util.as_local(until) if False else until
        assert local.astimezone(dt_util.get_time_zone("America/Chicago")).hour == 0

        # Services.
        await hass.services.async_call(
            DOMAIN,
            "set_quiet_mode",
            {"enabled": True, "duration": {"minutes": 45}},
            blocking=True,
        )
        args = client.set_dnd.await_args.args
        delta = (args[2] - dt_util.utcnow()).total_seconds()
        assert 44 * 60 < delta <= 45 * 60 + 5

        await hass.services.async_call(
            DOMAIN, "set_quiet_mode", {"enabled": False}, blocking=True
        )
        client.set_dnd.assert_awaited_with("sub-1", False, None)

        await hass.services.async_call(
            DOMAIN, "approve_contact", {"contact_id": "c2"}, blocking=True
        )
        client.approve_contact.assert_awaited_with("sub-1", "c2")
        await hass.services.async_call(
            DOMAIN, "deny_contact", {"contact_id": "c2"}, blocking=True
        )
        client.deny_contact.assert_awaited_with("sub-1", "c2")

        before = client.get_subscription.await_count
        await hass.services.async_call(DOMAIN, "refresh", {}, blocking=True)
        assert client.get_subscription.await_count > before

        # Rotated tokens are persisted to the config entry.
        persist = cls.call_args.kwargs["on_token_update"]
        await persist(TinCanTokens("access-2", "refresh-2", 1, 2))
        assert entry.data["refresh_token"] == "refresh-2"
        assert entry.data["token"] == "access-2"
        assert entry.data["email"] == "me@example.com"

        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.NOT_LOADED


async def test_config_flow_single_subscription(hass):
    from homeassistant.data_entry_flow import FlowResultType

    client = AsyncMock()
    client.login.return_value = TinCanTokens("a", "r", 1, 2)
    client.tokens = TinCanTokens("a", "r", 1, 2)
    client.get_subscriptions.return_value = [
        {"subscription_id": "sub-1", "phone_number": "+15555550100"}
    ]
    with (
        patch(
            "custom_components.tincan.config_flow.TinCanApiClient", return_value=client
        ),
        patch("custom_components.tincan.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "user"}
        )
        assert result["type"] is FlowResultType.FORM
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"email": "me@example.com", "password": "pw"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["subscription_id"] == "sub-1"
    assert result["data"]["refresh_token"] == "r"
    assert "password" not in result["data"]
    assert result["data"]["device_id"]


async def test_config_flow_invalid_auth(hass):
    from homeassistant.data_entry_flow import FlowResultType

    from custom_components.tincan.api import TinCanAuthError

    client = AsyncMock()
    client.login.side_effect = TinCanAuthError("nope")
    with patch(
        "custom_components.tincan.config_flow.TinCanApiClient", return_value=client
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "user"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"email": "me@example.com", "password": "bad"}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}
