"""Base entities and parsing helpers for Tin Can."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONTACT_STATUS_PENDING, DOMAIN, MANUFACTURER
from .coordinator import (
    TinCanCallData,
    TinCanCdrCoordinator,
    TinCanStatusCoordinator,
    TinCanStatusData,
    parse_api_datetime,
)


def device_info(subscription_id: str, status: TinCanStatusData | None) -> DeviceInfo:
    """Return the device info shared by all Tin Can entities."""
    info = DeviceInfo(
        identifiers={(DOMAIN, subscription_id)},
        manufacturer=MANUFACTURER,
        name="Tin Can",
        model="Tin Can phone",
    )
    if status is not None:
        dev = status.device
        tel = status.telemetry
        if dev.get("name"):
            info["name"] = str(dev["name"])
        if tel.get("firmware_version"):
            info["sw_version"] = str(tel["firmware_version"])
        if tel.get("hardware_revision") is not None:
            info["hw_version"] = str(tel["hardware_revision"])
        if dev.get("device_type"):
            info["model"] = f"Tin Can ({dev['device_type']})"
    return info


class TinCanStatusEntity(CoordinatorEntity[TinCanStatusCoordinator]):
    """Base for entities backed by the status coordinator."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: TinCanStatusCoordinator, key: str) -> None:
        """Initialize."""
        super().__init__(coordinator)
        self._key = key
        self._attr_unique_id = f"{coordinator.subscription_id}_{key}"
        self._attr_translation_key = key

    @property
    def device_info(self) -> DeviceInfo:
        """Return device info."""
        return device_info(self.coordinator.subscription_id, self.coordinator.data)

    @property
    def status(self) -> TinCanStatusData:
        """Return current status data."""
        return self.coordinator.data or TinCanStatusData()


class TinCanCallEntity(CoordinatorEntity[TinCanCdrCoordinator]):
    """Base for entities backed by the call-history coordinator."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: TinCanCdrCoordinator,
        status_coordinator: TinCanStatusCoordinator,
        key: str,
    ) -> None:
        """Initialize."""
        super().__init__(coordinator)
        self._status_coordinator = status_coordinator
        self._key = key
        self._attr_unique_id = f"{coordinator.subscription_id}_{key}"
        self._attr_translation_key = key

    @property
    def device_info(self) -> DeviceInfo:
        """Return device info."""
        return device_info(
            self.coordinator.subscription_id, self._status_coordinator.data
        )

    @property
    def calls(self) -> TinCanCallData:
        """Return current call data."""
        return self.coordinator.data or TinCanCallData()


# ------------------------------------------------------------------- parsing
def quiet_mode_enabled(subscription: dict[str, Any]) -> bool | None:
    """Return whether quiet mode (DND) is on."""
    value = subscription.get("dnd_enabled")
    if value is None:
        return None
    return bool(value)


def quiet_mode_until(subscription: dict[str, Any]) -> datetime | None:
    """Return when quiet mode ends, if the API reports it."""
    if not subscription.get("dnd_enabled"):
        return None
    return parse_api_datetime(subscription.get("dnd_until"))


def device_online(status: TinCanStatusData) -> bool | None:
    """Return whether the phone is online."""
    tel = status.telemetry
    if isinstance(tel.get("online"), bool):
        return tel["online"]
    dev_status = status.device.get("device_status")
    if isinstance(dev_status, str):
        return dev_status.lower() == "online"
    return None


def availability_state(availability: dict[str, Any]) -> str | None:
    """Return 'available' or 'unavailable'."""
    value = availability.get("availability")
    if value is None:
        return None
    return "available" if bool(value) else "unavailable"


def is_pending_contact(contact: dict[str, Any]) -> bool:
    """Return True if a contact (or any of its numbers) awaits approval."""
    if str(contact.get("status") or "").lower() == CONTACT_STATUS_PENDING:
        return True
    numbers = contact.get("contact_numbers")
    if isinstance(numbers, list):
        return any(
            isinstance(n, dict)
            and str(n.get("request_status") or "").lower() == CONTACT_STATUS_PENDING
            for n in numbers
        )
    return False


def pending_contacts(contacts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return contacts awaiting approval."""
    return [c for c in contacts if is_pending_contact(c)]


def wifi_rssi(status: TinCanStatusData) -> int | None:
    """Return Wi-Fi RSSI in dBm."""
    value = status.telemetry.get("wifi_rssi")
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None
