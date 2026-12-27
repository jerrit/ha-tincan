"""The Tin Can integration."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .api import TinCanApiClient, TinCanError, TinCanTokens
from .const import (
    ATTR_CONFIG_ENTRY_ID,
    ATTR_CONTACT_ID,
    ATTR_DURATION,
    ATTR_ENABLED,
    ATTR_UNTIL,
    CONF_CDR_SCAN_INTERVAL,
    CONF_DEVICE_ID,
    CONF_REFRESH_TOKEN,
    CONF_REFRESH_TOKEN_EXPIRES,
    CONF_STATUS_SCAN_INTERVAL,
    CONF_SUBSCRIPTION_ID,
    CONF_TOKEN,
    CONF_TOKEN_EXPIRES,
    DEFAULT_CDR_SCAN_INTERVAL,
    DEFAULT_STATUS_SCAN_INTERVAL,
    DOMAIN,
    MIN_CDR_SCAN_INTERVAL,
    MIN_STATUS_SCAN_INTERVAL,
    SERVICE_APPROVE_CONTACT,
    SERVICE_DENY_CONTACT,
    SERVICE_REFRESH,
    SERVICE_SET_QUIET_MODE,
)
from .coordinator import TinCanCdrCoordinator, TinCanStatusCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.SWITCH,
    Platform.BUTTON,
]


@dataclass
class TinCanRuntimeData:
    """Objects stored on the config entry."""

    client: TinCanApiClient
    cdr: TinCanCdrCoordinator
    status: TinCanStatusCoordinator


type TinCanConfigEntry = ConfigEntry[TinCanRuntimeData]

_ENTRY_FIELD = {vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string}

SET_QUIET_MODE_SCHEMA = vol.Schema(
    {
        **_ENTRY_FIELD,
        vol.Required(ATTR_ENABLED): cv.boolean,
        vol.Optional(ATTR_DURATION): vol.All(
            cv.time_period, lambda v: v if v.total_seconds() > 0 else _bad_duration()
        ),
        vol.Optional(ATTR_UNTIL): cv.datetime,
    }
)
CONTACT_SCHEMA = vol.Schema(
    {
        **_ENTRY_FIELD,
        vol.Required(ATTR_CONTACT_ID): vol.All(cv.string, vol.Length(min=1)),
    }
)
REFRESH_SCHEMA = vol.Schema(_ENTRY_FIELD)


def _bad_duration() -> None:
    raise vol.Invalid("duration must be greater than zero")


def _interval(entry: ConfigEntry, key: str, default: int, minimum: int) -> timedelta:
    try:
        seconds = int(entry.options.get(key, default))
    except (TypeError, ValueError):
        seconds = default
    return timedelta(seconds=max(seconds, minimum))


async def async_setup_entry(hass: HomeAssistant, entry: TinCanConfigEntry) -> bool:
    """Set up Tin Can from a config entry."""

    async def _persist_tokens(tokens: TinCanTokens) -> None:
        # The refresh token rotates on every refresh; persist immediately.
        hass.config_entries.async_update_entry(
            entry,
            data={
                **entry.data,
                CONF_TOKEN: tokens.token,
                CONF_TOKEN_EXPIRES: tokens.token_expires,
                CONF_REFRESH_TOKEN: tokens.refresh_token,
                CONF_REFRESH_TOKEN_EXPIRES: tokens.refresh_token_expires,
            },
        )

    client = TinCanApiClient(
        async_get_clientsession(hass),
        entry.data[CONF_DEVICE_ID],
        tokens=TinCanTokens(
            token=entry.data[CONF_TOKEN],
            refresh_token=entry.data[CONF_REFRESH_TOKEN],
            token_expires=entry.data.get(CONF_TOKEN_EXPIRES),
            refresh_token_expires=entry.data.get(CONF_REFRESH_TOKEN_EXPIRES),
        ),
        on_token_update=_persist_tokens,
    )

    cdr = TinCanCdrCoordinator(
        hass,
        entry,
        client,
        _interval(
            entry,
            CONF_CDR_SCAN_INTERVAL,
            DEFAULT_CDR_SCAN_INTERVAL,
            MIN_CDR_SCAN_INTERVAL,
        ),
    )
    status = TinCanStatusCoordinator(
        hass,
        entry,
        client,
        _interval(
            entry,
            CONF_STATUS_SCAN_INTERVAL,
            DEFAULT_STATUS_SCAN_INTERVAL,
            MIN_STATUS_SCAN_INTERVAL,
        ),
    )

    await status.async_config_entry_first_refresh()
    await cdr.async_config_entry_first_refresh()

    entry.runtime_data = TinCanRuntimeData(client=client, cdr=cdr, status=status)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _async_register_services(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: TinCanConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


def _resolve_entries(hass: HomeAssistant, call: ServiceCall) -> list[TinCanConfigEntry]:
    entries = [
        e
        for e in hass.config_entries.async_loaded_entries(DOMAIN)
        if hasattr(e, "runtime_data")
    ]
    wanted = call.data.get(ATTR_CONFIG_ENTRY_ID)
    if wanted:
        entries = [e for e in entries if e.entry_id == wanted]
        if not entries:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="entry_not_found",
                translation_placeholders={"entry_id": str(wanted)},
            )
    if not entries:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="no_entries"
        )
    return entries


def _async_register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_REFRESH):
        return

    async def handle_set_quiet_mode(call: ServiceCall) -> None:
        enabled: bool = call.data[ATTR_ENABLED]
        until: datetime | None = None
        if enabled:
            if ATTR_UNTIL in call.data:
                until = call.data[ATTR_UNTIL]
                if until.tzinfo is None:
                    until = until.replace(tzinfo=dt_util.DEFAULT_TIME_ZONE)
            elif ATTR_DURATION in call.data:
                until = dt_util.utcnow() + call.data[ATTR_DURATION]
        for entry in _resolve_entries(hass, call):
            runtime = entry.runtime_data
            try:
                await runtime.client.set_dnd(
                    entry.data[CONF_SUBSCRIPTION_ID], enabled, until
                )
            except TinCanError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="quiet_mode_failed",
                    translation_placeholders={"error": str(err)},
                ) from err
            await runtime.status.async_request_refresh()

    async def _contact_action(call: ServiceCall, approve: bool) -> None:
        contact_id = str(call.data[ATTR_CONTACT_ID]).strip()
        for entry in _resolve_entries(hass, call):
            runtime = entry.runtime_data
            try:
                if approve:
                    await runtime.client.approve_contact(
                        entry.data[CONF_SUBSCRIPTION_ID], contact_id
                    )
                else:
                    await runtime.client.deny_contact(
                        entry.data[CONF_SUBSCRIPTION_ID], contact_id
                    )
            except TinCanError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="contact_action_failed",
                    translation_placeholders={"error": str(err)},
                ) from err
            await runtime.status.async_request_refresh()

    async def handle_approve(call: ServiceCall) -> None:
        await _contact_action(call, True)

    async def handle_deny(call: ServiceCall) -> None:
        await _contact_action(call, False)

    async def handle_refresh(call: ServiceCall) -> None:
        for entry in _resolve_entries(hass, call):
            await entry.runtime_data.status.async_refresh()
            await entry.runtime_data.cdr.async_refresh()

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_QUIET_MODE,
        handle_set_quiet_mode,
        schema=SET_QUIET_MODE_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_APPROVE_CONTACT, handle_approve, schema=CONTACT_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_DENY_CONTACT, handle_deny, schema=CONTACT_SCHEMA
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_REFRESH,
        handle_refresh,
        schema=REFRESH_SCHEMA,
        supports_response=SupportsResponse.NONE,
    )
