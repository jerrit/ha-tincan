"""Data update coordinators for the Tin Can integration."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    TinCanApiClient,
    TinCanApiError,
    TinCanAuthError,
    TinCanConnectionError,
    TinCanError,
)
from .const import (
    CDR_PAGE_LIMIT,
    CONF_SUBSCRIPTION_ID,
    DIRECTION_INCOMING,
    DIRECTION_OUTGOING,
    DOMAIN,
    EVENT_TINCAN_CALL,
    EVENT_TINCAN_INCOMING_CALL,
    EVENT_TINCAN_OUTGOING_CALL,
    STATUS_MISSED,
    STATUS_VOICEMAIL,
)

_LOGGER = logging.getLogger(__name__)

# Keep the seen-call set bounded.
_MAX_SEEN = 500


def parse_api_datetime(value: Any) -> datetime | None:
    """Parse an ISO-8601 timestamp from the API into an aware datetime."""
    if not value or not isinstance(value, str):
        return None
    parsed = dt_util.parse_datetime(value)
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt_util.UTC)
    return parsed


def _clean(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def call_direction(record: dict[str, Any]) -> str:
    """Return 'outgoing' or 'incoming' for a CDR.

    Observed call_type values: incoming, outgoing, missed. Missed/voicemail
    records with call_type 'missed' are inbound calls.
    """
    call_type = str(record.get("call_type") or "").lower()
    if call_type == DIRECTION_OUTGOING:
        return DIRECTION_OUTGOING
    return DIRECTION_INCOMING


def normalize_call(record: dict[str, Any], subscription_id: str) -> dict[str, Any]:
    """Turn a raw CDR into the event/entity payload."""
    direction = call_direction(record)
    if direction == DIRECTION_OUTGOING:
        name = _clean(record.get("to_name"))
        number = _clean(record.get("to_number"))
    else:
        name = _clean(record.get("from_name"))
        number = _clean(record.get("from_number"))
    status = _clean(record.get("status"))
    start = parse_api_datetime(record.get("start_time"))
    duration = record.get("duration")
    try:
        duration = int(duration) if duration is not None else None
    except (TypeError, ValueError):
        duration = None
    return {
        "call_id": _clean(record.get("call_id")),
        "subscription_id": subscription_id,
        "direction": direction,
        "call_type": _clean(record.get("call_type")),
        "status": status,
        "caller_name": name,
        "caller_number": number,
        "display_caller": name or number or "Unknown",
        "duration": duration,
        "start_time": start.isoformat() if start else _clean(record.get("start_time")),
        "other_party_is_tincan": bool(record.get("other_party_is_tincan")),
        "missed": (status or "").lower() in (STATUS_MISSED, STATUS_VOICEMAIL)
        and direction == DIRECTION_INCOMING,
    }


def _sort_key(call: dict[str, Any]) -> datetime:
    return parse_api_datetime(call.get("start_time")) or dt_util.utc_from_timestamp(0)


# When the API returns several legs for one call_id (seen: an answered
# "incoming/completed" leg plus a phantom "missed/missed" leg a minute later),
# the highest-ranked status wins so an answered call is never reported missed.
_STATUS_RANK = {"completed": 3, STATUS_VOICEMAIL: 2, STATUS_MISSED: 1}


def merge_call_legs(calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collapse records sharing a call_id into one call."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for call in calls:
        groups.setdefault(call["call_id"], []).append(call)
    merged: list[dict[str, Any]] = []
    for legs in groups.values():
        if len(legs) == 1:
            merged.append(legs[0])
            continue
        best = max(
            legs,
            key=lambda c: (
                _STATUS_RANK.get((c.get("status") or "").lower(), 0),
                c.get("duration") or 0,
            ),
        )
        earliest = min(legs, key=_sort_key)
        merged.append({**best, "start_time": earliest.get("start_time")})
    return merged


@dataclass
class TinCanCallData:
    """Processed call history."""

    calls: list[dict[str, Any]] = field(default_factory=list)
    total: int | None = None

    @property
    def last_call(self) -> dict[str, Any] | None:
        """Return the most recent call, if any."""
        return self.calls[0] if self.calls else None

    @property
    def last_incoming_call(self) -> dict[str, Any] | None:
        """Return the most recent incoming call, if any."""
        for call in self.calls:
            if call.get("direction") == DIRECTION_INCOMING:
                return call
        return None

    @property
    def last_outgoing_call(self) -> dict[str, Any] | None:
        """Return the most recent outgoing call, if any."""
        for call in self.calls:
            if call.get("direction") == DIRECTION_OUTGOING:
                return call
        return None


class TinCanCdrCoordinator(DataUpdateCoordinator[TinCanCallData]):
    """Poll call history and fire ``tincan_call`` for new calls and status changes."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: TinCanApiClient,
        interval: timedelta,
    ) -> None:
        """Initialize."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_calls",
            update_interval=interval,
        )
        self.client = client
        self.subscription_id: str = entry.data[CONF_SUBSCRIPTION_ID]
        # Map call_id -> last seen status so status transitions (e.g. missed -> completed)
        # emit an update event instead of being silently ignored.
        self._seen: dict[str, str | None] = {}
        self._seeded = False

    async def _async_update_data(self) -> TinCanCallData:
        try:
            data = await self.client.get_cdrs(
                self.subscription_id, page=1, limit=CDR_PAGE_LIMIT
            )
        except TinCanAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except (TinCanConnectionError, TinCanApiError, TinCanError) as err:
            raise UpdateFailed(str(err)) from err

        records = [r for r in data.get("records") or [] if isinstance(r, dict)]
        calls = [normalize_call(r, self.subscription_id) for r in records]
        calls = merge_call_legs([c for c in calls if c["call_id"]])
        calls.sort(key=_sort_key, reverse=True)

        if not self._seeded:
            # First successful refresh: remember existing calls without announcing.
            for call in calls:
                self._seen[call["call_id"]] = call["status"]
            self._seeded = True
        else:
            device_id = self._device_registry_id()
            # Fire oldest first so automations see calls in chronological order.
            for call in sorted(calls, key=_sort_key):
                cid = call["call_id"]
                status = call["status"]
                payload: dict[str, Any] | None = None
                if cid not in self._seen:
                    self._seen[cid] = status
                    payload = {
                        **call,
                        "device_id": device_id,
                        "update": False,
                        "previous_status": None,
                    }
                elif self._seen[cid] != status:
                    prev_status = self._seen[cid]
                    self._seen[cid] = status
                    payload = {
                        **call,
                        "device_id": device_id,
                        "update": True,
                        "previous_status": prev_status,
                    }
                if payload is not None:
                    self.hass.bus.async_fire(EVENT_TINCAN_CALL, payload)
                    dir_event = (
                        EVENT_TINCAN_OUTGOING_CALL
                        if call.get("direction") == DIRECTION_OUTGOING
                        else EVENT_TINCAN_INCOMING_CALL
                    )
                    self.hass.bus.async_fire(dir_event, payload)

        if len(self._seen) > _MAX_SEEN:
            self._seen = {c["call_id"]: c["status"] for c in calls}

        total = data.get("total")
        return TinCanCallData(
            calls=calls, total=total if isinstance(total, int) else None
        )

    def _device_registry_id(self) -> str | None:
        from homeassistant.helpers import device_registry as dr

        registry = dr.async_get(self.hass)
        device = registry.async_get_device(identifiers={(DOMAIN, self.subscription_id)})
        return device.id if device else None


@dataclass
class TinCanStatusData:
    """Snapshot of subscription, device, availability and contacts."""

    subscription: dict[str, Any] = field(default_factory=dict)
    devices: list[dict[str, Any]] = field(default_factory=list)
    availability: dict[str, Any] = field(default_factory=dict)
    time_conditions: list[dict[str, Any]] = field(default_factory=list)
    contacts: list[dict[str, Any]] = field(default_factory=list)
    user: dict[str, Any] = field(default_factory=dict)

    @property
    def device(self) -> dict[str, Any]:
        """Return the primary Tin Can device."""
        for dev in self.devices:
            if str(dev.get("device_type") or "").upper() == "TINCAN":
                return dev
        return self.devices[0] if self.devices else {}

    @property
    def telemetry(self) -> dict[str, Any]:
        """Return telemetry of the primary device."""
        tel = self.device.get("telemetry")
        return tel if isinstance(tel, dict) else {}


class TinCanStatusCoordinator(DataUpdateCoordinator[TinCanStatusData]):
    """Poll subscription status, devices, availability and contacts."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: TinCanApiClient,
        interval: timedelta,
    ) -> None:
        """Initialize."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_status",
            update_interval=interval,
        )
        self.client = client
        self.subscription_id: str = entry.data[CONF_SUBSCRIPTION_ID]

    async def _async_update_data(self) -> TinCanStatusData:
        sub = self.subscription_id
        try:
            (
                subscription,
                devices,
                availability,
                conditions,
                contacts,
            ) = await asyncio.gather(
                self.client.get_subscription(sub),
                self.client.get_devices(sub),
                self.client.get_availability(sub),
                self.client.get_time_conditions(sub),
                self.client.get_contacts(sub),
            )
            user = (
                self.data.user if self.data else None
            ) or await self.client.get_user()
        except TinCanAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except (TinCanConnectionError, TinCanApiError, TinCanError) as err:
            raise UpdateFailed(str(err)) from err
        return TinCanStatusData(
            subscription=subscription,
            devices=devices,
            availability=availability,
            time_conditions=conditions,
            contacts=contacts,
            user=user,
        )
