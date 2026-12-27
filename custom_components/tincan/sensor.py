"""Sensors for the Tin Can integration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import SIGNAL_STRENGTH_DECIBELS_MILLIWATT, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import TinCanConfigEntry
from .coordinator import parse_api_datetime
from .entity import (
    TinCanCallEntity,
    TinCanStatusEntity,
    availability_state,
    pending_contacts,
    quiet_mode_until,
    wifi_rssi,
)


@dataclass(frozen=True, kw_only=True)
class TinCanStatusSensorDescription(SensorEntityDescription):
    """Status sensor description."""

    value_fn: Callable[[TinCanStatusEntity], Any]
    attrs_fn: Callable[[TinCanStatusEntity], dict[str, Any]] | None = None


def _pending_attrs(entity: TinCanStatusEntity) -> dict[str, Any]:
    pending = pending_contacts(entity.status.contacts)
    return {
        "pending": [{"contact_id": c.get("id"), "name": c.get("name")} for c in pending]
    }


def _quiet_attrs(entity: TinCanStatusEntity) -> dict[str, Any]:
    sub = entity.status.subscription
    return {"dnd_type": sub.get("dnd_type"), "dnd_enabled": sub.get("dnd_enabled")}


def _availability_attrs(entity: TinCanStatusEntity) -> dict[str, Any]:
    avail = entity.status.availability
    active = [
        {
            "name": t.get("name"),
            "type": t.get("type"),
            "day": t.get("day"),
            "start_time": t.get("start_time"),
            "end_time": t.get("end_time"),
        }
        for t in entity.status.time_conditions
        if t.get("active")
    ]
    return {"until": avail.get("until"), "active_time_conditions": active}


STATUS_SENSORS: tuple[TinCanStatusSensorDescription, ...] = (
    TinCanStatusSensorDescription(
        key="pending_contact_requests",
        translation_key="pending_contact_requests",
        icon="mdi:account-clock",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda e: len(pending_contacts(e.status.contacts)),
        attrs_fn=_pending_attrs,
    ),
    TinCanStatusSensorDescription(
        key="quiet_mode_until",
        translation_key="quiet_mode_until",
        icon="mdi:minus-circle-off-outline",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda e: quiet_mode_until(e.status.subscription),
        attrs_fn=_quiet_attrs,
    ),
    TinCanStatusSensorDescription(
        key="availability",
        translation_key="availability",
        icon="mdi:phone-clock",
        device_class=SensorDeviceClass.ENUM,
        options=["available", "unavailable"],
        value_fn=lambda e: availability_state(e.status.availability),
        attrs_fn=_availability_attrs,
    ),
    TinCanStatusSensorDescription(
        key="sip_status",
        translation_key="sip_status",
        icon="mdi:phone-voip",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: e.status.telemetry.get("sip_status"),
    ),
    TinCanStatusSensorDescription(
        key="wifi_signal",
        translation_key="wifi_signal",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: wifi_rssi(e.status),
    ),
    TinCanStatusSensorDescription(
        key="firmware_version",
        translation_key="firmware_version",
        icon="mdi:chip",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: e.status.telemetry.get("firmware_version"),
    ),
)


class TinCanStatusSensor(TinCanStatusEntity, SensorEntity):
    """A sensor backed by the status coordinator."""

    entity_description: TinCanStatusSensorDescription

    def __init__(self, coordinator, description: TinCanStatusSensorDescription) -> None:
        """Initialize."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        """Return the sensor value."""
        return self.entity_description.value_fn(self)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return extra attributes."""
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self)


def _call_attrs(call: dict[str, Any] | None) -> dict[str, Any] | None:
    if not call:
        return None
    return {
        k: call.get(k)
        for k in (
            "call_id",
            "caller_name",
            "caller_number",
            "direction",
            "call_type",
            "status",
            "duration",
            "start_time",
            "other_party_is_tincan",
        )
    }


class TinCanLastCallerSensor(TinCanCallEntity, SensorEntity):
    """Most recent caller / other party (all directions)."""

    _attr_icon = "mdi:phone-log"

    def _target_call(self) -> dict[str, Any] | None:
        return self.calls.last_call

    @property
    def native_value(self) -> str | None:
        """Return display caller of the call."""
        last = self._target_call()
        return last["display_caller"] if last else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return details of the call."""
        return _call_attrs(self._target_call())


class TinCanLastIncomingCallerSensor(TinCanLastCallerSensor):
    """Most recent incoming caller."""

    _attr_icon = "mdi:phone-incoming"

    def _target_call(self) -> dict[str, Any] | None:
        return self.calls.last_incoming_call


class TinCanLastOutgoingCallerSensor(TinCanLastCallerSensor):
    """Most recent outgoing call target."""

    _attr_icon = "mdi:phone-outgoing"

    def _target_call(self) -> dict[str, Any] | None:
        return self.calls.last_outgoing_call


class TinCanLastCallStatusSensor(TinCanCallEntity, SensorEntity):
    """Status of the most recent call."""

    _attr_icon = "mdi:phone-log"

    def _target_call(self) -> dict[str, Any] | None:
        return self.calls.last_call

    @property
    def native_value(self) -> str | None:
        """Return call status."""
        last = self._target_call()
        return last.get("status") if last else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return direction of the call."""
        last = self._target_call()
        if not last:
            return None
        return {"direction": last.get("direction"), "call_type": last.get("call_type")}


class TinCanLastIncomingCallStatusSensor(TinCanLastCallStatusSensor):
    """Status of the most recent incoming call."""

    _attr_icon = "mdi:phone-incoming"

    def _target_call(self) -> dict[str, Any] | None:
        return self.calls.last_incoming_call


class TinCanLastOutgoingCallStatusSensor(TinCanLastCallStatusSensor):
    """Status of the most recent outgoing call."""

    _attr_icon = "mdi:phone-outgoing"

    def _target_call(self) -> dict[str, Any] | None:
        return self.calls.last_outgoing_call


class TinCanLastCallTimeSensor(TinCanCallEntity, SensorEntity):
    """Start time of the most recent call."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:clock-outline"

    def _target_call(self) -> dict[str, Any] | None:
        return self.calls.last_call

    @property
    def native_value(self) -> datetime | None:
        """Return call start time."""
        last = self._target_call()
        return parse_api_datetime(last.get("start_time")) if last else None


class TinCanLastIncomingCallTimeSensor(TinCanLastCallTimeSensor):
    """Start time of the most recent incoming call."""

    def _target_call(self) -> dict[str, Any] | None:
        return self.calls.last_incoming_call


class TinCanLastOutgoingCallTimeSensor(TinCanLastCallTimeSensor):
    """Start time of the most recent outgoing call."""

    def _target_call(self) -> dict[str, Any] | None:
        return self.calls.last_outgoing_call


class TinCanMissedCallsTodaySensor(TinCanCallEntity, SensorEntity):
    """Number of missed incoming calls today (local time).

    Counted from the most recent page of call history.
    """

    _attr_icon = "mdi:phone-missed"
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> int:
        """Return missed calls today."""
        today = dt_util.now().date()
        count = 0
        for call in self.calls.calls:
            if not call.get("missed"):
                continue
            start = parse_api_datetime(call.get("start_time"))
            if start is not None and dt_util.as_local(start).date() == today:
                count += 1
        return count


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TinCanConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Tin Can sensors."""
    runtime = entry.runtime_data
    calls = runtime.cdr
    status = runtime.status
    entities: list[SensorEntity] = [
        TinCanLastCallerSensor(calls, status, "last_caller"),
        TinCanLastCallStatusSensor(calls, status, "last_call_status"),
        TinCanLastCallTimeSensor(calls, status, "last_call_time"),
        TinCanLastIncomingCallerSensor(calls, status, "last_incoming_caller"),
        TinCanLastIncomingCallStatusSensor(calls, status, "last_incoming_call_status"),
        TinCanLastIncomingCallTimeSensor(calls, status, "last_incoming_call_time"),
        TinCanLastOutgoingCallerSensor(calls, status, "last_outgoing_caller"),
        TinCanLastOutgoingCallStatusSensor(calls, status, "last_outgoing_call_status"),
        TinCanLastOutgoingCallTimeSensor(calls, status, "last_outgoing_call_time"),
        TinCanMissedCallsTodaySensor(calls, status, "missed_calls_today"),
    ]
    entities.extend(TinCanStatusSensor(status, desc) for desc in STATUS_SENSORS)
    async_add_entities(entities)
