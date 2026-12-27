"""Buttons for the Tin Can integration."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import TinCanConfigEntry
from .api import TinCanError
from .const import DOMAIN
from .entity import TinCanStatusEntity
from .quiet import in_minutes, tomorrow_midnight


class TinCanQuietModeButton(TinCanStatusEntity, ButtonEntity):
    """Enable quiet mode for a period."""

    _attr_icon = "mdi:minus-circle-off-outline"

    def __init__(self, coordinator, key: str, minutes: float | None) -> None:
        """Initialize. ``minutes`` None means until tomorrow."""
        super().__init__(coordinator, key)
        self._minutes = minutes

    def _until(self) -> datetime:
        if self._minutes is not None:
            return in_minutes(self._minutes)
        user = self.status.user or {}
        tz = user.get("time_zone") or (user.get("settings") or {}).get("timezone")
        return tomorrow_midnight(tz if isinstance(tz, str) else None)

    async def async_press(self) -> None:
        """Enable quiet mode until the computed time."""
        try:
            await self.coordinator.client.set_dnd(
                self.coordinator.subscription_id, True, self._until()
            )
        except TinCanError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="quiet_mode_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        await self.coordinator.async_request_refresh()


class TinCanRefreshButton(TinCanStatusEntity, ButtonEntity):
    """Refresh all Tin Can data now."""

    _attr_icon = "mdi:refresh"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    async def async_press(self) -> None:
        """Refresh both coordinators."""
        runtime = self.coordinator.config_entry.runtime_data
        await runtime.status.async_refresh()
        await runtime.cdr.async_refresh()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TinCanConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Tin Can buttons."""
    status = entry.runtime_data.status
    async_add_entities(
        [
            TinCanQuietModeButton(status, "quiet_mode_30_min", 30),
            TinCanQuietModeButton(status, "quiet_mode_1_hour", 60),
            TinCanQuietModeButton(status, "quiet_mode_until_tomorrow", None),
            TinCanRefreshButton(status, "refresh_now"),
        ]
    )
