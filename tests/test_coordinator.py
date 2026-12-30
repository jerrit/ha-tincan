"""Tests for call diffing, event firing and entity parsing."""

from __future__ import annotations

from homeassistant.core import callback

from datetime import timedelta

from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tincan.const import (
    CONF_DEVICE_ID,
    CONF_REFRESH_TOKEN,
    CONF_SUBSCRIPTION_ID,
    CONF_TOKEN,
    DOMAIN,
    EVENT_TINCAN_CALL,
    EVENT_TINCAN_INCOMING_CALL,
    EVENT_TINCAN_OUTGOING_CALL,
)
from custom_components.tincan.coordinator import (
    TinCanCdrCoordinator,
    TinCanStatusData,
    call_direction,
    merge_call_legs,
    normalize_call,
)
from custom_components.tincan.entity import (
    availability_state,
    device_online,
    is_pending_contact,
    pending_contacts,
    quiet_mode_enabled,
    quiet_mode_until,
    wifi_rssi,
)
from custom_components.tincan.quiet import tomorrow_midnight


def rec(call_id, start, status="completed", call_type="incoming", **kw):
    base = {
        "call_id": call_id,
        "start_time": start,
        "status": status,
        "call_type": call_type,
        "duration": 10,
        "from_name": "Grandma",
        "from_number": "+15555550101",
        "to_name": None,
        "to_number": "+15555550199",
        "other_party_is_tincan": False,
    }
    base.update(kw)
    return base


class FakeClient:
    def __init__(self, pages):
        self.pages = list(pages)

    async def get_cdrs(self, sub_id, page=1, limit=20):
        records = self.pages.pop(0) if self.pages else []
        return {"records": records, "total": len(records)}


def _entry():
    return MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_SUBSCRIPTION_ID: "sub-1",
            CONF_DEVICE_ID: "dev",
            CONF_TOKEN: "t",
            CONF_REFRESH_TOKEN: "r",
        },
        unique_id="sub-1",
    )


async def test_first_refresh_seeds_without_events(hass):
    entry = _entry()
    entry.add_to_hass(hass)
    client = FakeClient([[rec("a", "2026-12-27T15:00:00.000Z")]])
    coord = TinCanCdrCoordinator(hass, entry, client, timedelta(seconds=15))
    events = []
    hass.bus.async_listen(EVENT_TINCAN_CALL, lambda e: events.append(e.data))
    await coord.async_refresh()
    await hass.async_block_till_done()
    assert events == []
    assert coord.data.last_call["call_id"] == "a"
    assert coord.data.last_call["display_caller"] == "Grandma"


async def test_new_calls_fire_events_oldest_first(hass):
    entry = _entry()
    entry.add_to_hass(hass)
    client = FakeClient(
        [
            [rec("a", "2026-12-27T15:00:00.000Z")],
            [
                rec(
                    "c",
                    "2026-12-27T16:10:00.000Z",
                    status="missed",
                    call_type="missed",
                    from_name="Dad",
                ),
                rec(
                    "b",
                    "2026-12-27T16:00:00.000Z",
                    call_type="outgoing",
                    to_name="Nina",
                    from_name=None,
                ),
                rec("a", "2026-12-27T15:00:00.000Z"),
            ],
            [
                rec(
                    "c",
                    "2026-12-27T16:10:00.000Z",
                    status="missed",
                    call_type="missed",
                    from_name="Dad",
                ),
                rec("b", "2026-12-27T16:00:00.000Z"),
                rec("a", "2026-12-27T15:00:00.000Z"),
            ],
        ]
    )
    coord = TinCanCdrCoordinator(hass, entry, client, timedelta(seconds=15))
    events = []
    hass.bus.async_listen(EVENT_TINCAN_CALL, callback(lambda e: events.append(dict(e.data))))
    await coord.async_refresh()  # seed
    await coord.async_refresh()  # b and c are new
    await hass.async_block_till_done()
    assert [e["call_id"] for e in events] == ["b", "c"]
    assert events[0]["direction"] == "outgoing"
    assert events[0]["display_caller"] == "Nina"
    assert events[1]["direction"] == "incoming"
    assert events[1]["display_caller"] == "Dad"
    assert events[1]["missed"] is True
    assert events[1]["subscription_id"] == "sub-1"
    assert "device_id" in events[1]

    await coord.async_refresh()  # nothing new
    await hass.async_block_till_done()
    assert len(events) == 2


def test_normalize_call_fields():
    call = normalize_call(
        rec("x", "2026-12-27T16:13:00.353Z", status="voicemail", call_type="missed"),
        "sub-1",
    )
    assert call["direction"] == "incoming"
    assert call["missed"] is True
    assert call["caller_name"] == "Grandma"
    assert call["display_caller"] == "Grandma"
    assert call["start_time"].startswith("2026-12-27T16:13:00")

    unknown = normalize_call(
        rec("y", "2026-12-27T16:13:00Z", from_name="", from_number=None), "sub-1"
    )
    assert unknown["display_caller"] == "Unknown"

    number_only = normalize_call(
        rec("z", "2026-12-27T16:13:00Z", from_name=None), "sub-1"
    )
    assert number_only["display_caller"] == "+15555550101"
    assert call_direction({"call_type": "outgoing"}) == "outgoing"


def test_status_parsing():
    assert quiet_mode_enabled({"dnd_enabled": False}) is False
    assert quiet_mode_enabled({}) is None
    assert (
        quiet_mode_until({"dnd_enabled": False, "dnd_until": "2026-12-28T06:00:00Z"})
        is None
    )
    until = quiet_mode_until(
        {"dnd_enabled": True, "dnd_until": "2026-12-28T06:00:00.000Z"}
    )
    assert until is not None and until.hour == 6

    status = TinCanStatusData(
        devices=[
            {
                "device_type": "TINCAN",
                "device_status": "online",
                "telemetry": {
                    "online": True,
                    "wifi_rssi": -40,
                    "firmware_version": "1.7.7",
                },
            }
        ]
    )
    assert device_online(status) is True
    assert wifi_rssi(status) == -40
    assert availability_state({"availability": True}) == "available"
    assert availability_state({"availability": False}) == "unavailable"
    assert availability_state({}) is None


def test_pending_contacts():
    contacts = [
        {
            "id": 1,
            "name": "A",
            "status": "approved",
            "contact_numbers": [{"request_status": "approved"}],
        },
        {"id": 2, "name": "B", "status": "pending", "contact_numbers": []},
        {
            "id": 3,
            "name": "C",
            "status": "approved",
            "contact_numbers": [{"request_status": "pending"}],
        },
    ]
    assert [c["id"] for c in pending_contacts(contacts)] == [2, 3]
    assert not is_pending_contact(contacts[0])


def test_tomorrow_midnight():
    result = tomorrow_midnight("America/Chicago")
    assert result.hour == 0 and result.minute == 0
    assert result > dt_util.now()


async def test_call_status_change_fires_update_event(hass):
    """A ringing call initially marked missed should fire an update when answered."""
    entry = _entry()
    entry.add_to_hass(hass)
    client = FakeClient(
        [
            [rec("seed", "2026-12-27T15:00:00.000Z")],
            [
                rec(
                    "ring1",
                    "2026-12-27T16:15:00.000Z",
                    status="missed",
                    call_type="missed",
                    from_name="Dad",
                    duration=0,
                ),
                rec("seed", "2026-12-27T15:00:00.000Z"),
            ],
            [
                rec(
                    "ring1",
                    "2026-12-27T16:15:00.000Z",
                    status="missed",
                    call_type="missed",
                    from_name="Dad",
                    duration=0,
                ),
                rec("seed", "2026-12-27T15:00:00.000Z"),
            ],
            [
                rec(
                    "ring1",
                    "2026-12-27T16:15:00.000Z",
                    status="completed",
                    call_type="incoming",
                    from_name="Dad",
                    duration=42,
                ),
                rec("seed", "2026-12-27T15:00:00.000Z"),
            ],
            [
                rec(
                    "ring1",
                    "2026-12-27T16:15:00.000Z",
                    status="completed",
                    call_type="incoming",
                    from_name="Dad",
                    duration=42,
                ),
                rec("seed", "2026-12-27T15:00:00.000Z"),
            ],
        ]
    )
    coord = TinCanCdrCoordinator(hass, entry, client, timedelta(seconds=5))
    events = []
    hass.bus.async_listen(EVENT_TINCAN_CALL, callback(lambda e: events.append(dict(e.data))))

    await coord.async_refresh()  # seed
    await coord.async_refresh()  # initial ring (status=missed)
    await hass.async_block_till_done()
    await coord.async_refresh()  # unchanged -> no new event
    await coord.async_refresh()  # answered -> status=completed (update=True)
    await hass.async_block_till_done()
    await coord.async_refresh()  # unchanged -> no new event
    await hass.async_block_till_done()

    assert len(events) == 2
    assert events[0]["call_id"] == "ring1"
    assert events[0]["status"] == "missed"
    assert events[0]["update"] is False
    assert events[0]["previous_status"] is None

    assert events[1]["call_id"] == "ring1"
    assert events[1]["status"] == "completed"
    assert events[1]["previous_status"] == "missed"
    assert events[1]["update"] is True
    assert events[1]["missed"] is False
    assert events[1]["duration"] == 42


async def test_separate_incoming_and_outgoing_events_and_properties(hass):
    """Incoming and outgoing calls fire their own events and populate separate properties."""
    entry = _entry()
    entry.add_to_hass(hass)
    client = FakeClient(
        [
            [rec("seed", "2026-12-27T15:00:00.000Z")],
            [
                rec(
                    "in1",
                    "2026-12-27T16:20:00.000Z",
                    status="missed",
                    call_type="missed",
                    from_name="Grandma",
                ),
                rec(
                    "out1",
                    "2026-12-27T16:15:00.000Z",
                    status="completed",
                    call_type="outgoing",
                    from_name=None,
                    to_name="Nina",
                ),
                rec("seed", "2026-12-27T15:00:00.000Z"),
            ],
        ]
    )
    coord = TinCanCdrCoordinator(hass, entry, client, timedelta(seconds=15))
    inc_events, out_events = [], []
    hass.bus.async_listen(
        EVENT_TINCAN_INCOMING_CALL, callback(lambda e: inc_events.append(dict(e.data)))
    )
    hass.bus.async_listen(
        EVENT_TINCAN_OUTGOING_CALL, callback(lambda e: out_events.append(dict(e.data)))
    )

    await coord.async_refresh()
    await coord.async_refresh()
    await hass.async_block_till_done()

    assert [e["call_id"] for e in inc_events] == ["in1"]
    assert inc_events[0]["display_caller"] == "Grandma"
    assert [e["call_id"] for e in out_events] == ["out1"]
    assert out_events[0]["display_caller"] == "Nina"
    assert coord.data.last_incoming_call["call_id"] == "in1"
    assert coord.data.last_outgoing_call["call_id"] == "out1"


def test_merge_call_legs_prefers_answered_leg():
    answered = normalize_call(
        rec("x", "2026-12-30T14:00:50.282Z", duration=71, from_name="Dad"), "sub-1"
    )
    phantom = normalize_call(
        rec(
            "x",
            "2026-12-30T14:02:08.473Z",
            status="missed",
            call_type="missed",
            duration=71,
            from_name="Dad",
        ),
        "sub-1",
    )
    other = normalize_call(rec("y", "2026-12-30T13:00:00.000Z"), "sub-1")
    merged = merge_call_legs([phantom, answered, other])
    assert len(merged) == 2
    call = next(c for c in merged if c["call_id"] == "x")
    assert call["status"] == "completed"
    assert call["missed"] is False
    assert call["start_time"] == answered["start_time"]


async def test_duplicate_call_id_legs_do_not_flap(hass):
    """API returning answered + missed legs for one call_id must not re-fire."""
    legs = [
        rec(
            "x",
            "2026-12-30T14:02:08.473Z",
            status="missed",
            call_type="missed",
            from_name="Dad",
        ),
        rec("x", "2026-12-30T14:00:50.282Z", duration=71, from_name="Dad"),
    ]
    entry = _entry()
    entry.add_to_hass(hass)
    client = FakeClient([[], legs, legs, legs])
    coord = TinCanCdrCoordinator(hass, entry, client, timedelta(seconds=15))
    events = []
    hass.bus.async_listen(EVENT_TINCAN_CALL, callback(lambda e: events.append(dict(e.data))))
    for _ in range(4):
        await coord.async_refresh()
    await hass.async_block_till_done()
    assert len(events) == 1
    assert events[0]["status"] == "completed"
    assert events[0]["missed"] is False
    assert coord.data.last_incoming_call["status"] == "completed"
