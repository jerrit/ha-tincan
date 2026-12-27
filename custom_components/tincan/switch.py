"""Switches for the Tin Can integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import TinCanConfigEntry
from .api import TinCanError
from .const import DOMAIN
from .entity import TinCanStatusEntity, quiet_mode_enabled


class TinCanQuietModeSwitch(TinCanStatusEntity, SwitchEntity):
    """Toggle quiet mode (DND) on the Tin Can line."""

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

    async def _async_set(self, enabled: bool) -> None:
        try:
            await self.coordinator.client.set_dnd(
                self.coordinator.subscription_id, enabled
            )
        except TinCanError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="quiet_mode_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        await self.coordinator.async_request_refresh()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn quiet mode on (until turned off)."""
        await self._async_set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn quiet mode off."""
        await self._async_set(False)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TinCanConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Tin Can switches."""
    async_add_entities([TinCanQuietModeSwitch(entry.runtime_data.status, "quiet_mode")])
