"""Binary sensors for the Tin Can integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import TinCanConfigEntry
from .entity import TinCanStatusEntity, device_online, quiet_mode_enabled


class TinCanDeviceOnlineSensor(TinCanStatusEntity, BinarySensorEntity):
    """Whether the Tin Can phone is online."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool | None:
        """Return True if online."""
        return device_online(self.status)


class TinCanQuietModeSensor(TinCanStatusEntity, BinarySensorEntity):
    """Whether quiet mode (DND) is active."""

    _attr_icon = "mdi:minus-circle-off-outline"

    @property
    def is_on(self) -> bool | None:
        """Return True if quiet mode is on."""
        return quiet_mode_enabled(self.status.subscription)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return quiet mode details."""
        sub = self.status.subscription
        return {"dnd_until": sub.get("dnd_until"), "dnd_type": sub.get("dnd_type")}


class TinCanCallHoursSensor(TinCanStatusEntity, BinarySensorEntity):
    """Whether calls are currently allowed by the call-hours schedule."""

    _attr_icon = "mdi:clock-check-outline"

    @property
    def is_on(self) -> bool | None:
        """Return True if currently within call hours."""
        value = self.status.availability.get("availability")
        return None if value is None else bool(value)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return when availability next changes."""
        return {"until": self.status.availability.get("until")}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TinCanConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Tin Can binary sensors."""
    status = entry.runtime_data.status
    async_add_entities(
        [
            TinCanDeviceOnlineSensor(status, "device_online"),
            TinCanQuietModeSensor(status, "quiet_mode_active"),
            TinCanCallHoursSensor(status, "call_hours_active"),
        ]
    )
