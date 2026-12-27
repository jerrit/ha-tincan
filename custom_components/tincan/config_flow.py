"""Config flow for the Tin Can integration."""

from __future__ import annotations

import logging
import uuid
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    TinCanApiClient,
    TinCanApiError,
    TinCanAuthError,
    TinCanConnectionError,
    TinCanTokens,
)
from .const import (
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
    MAX_CDR_SCAN_INTERVAL,
    MAX_STATUS_SCAN_INTERVAL,
    MIN_CDR_SCAN_INTERVAL,
    MIN_STATUS_SCAN_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

EMAIL_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.EMAIL))
PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))

STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): EMAIL_SELECTOR,
        vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
    }
)


def _subscription_label(sub: dict[str, Any]) -> str:
    number = sub.get("phone_number") or sub.get("caller_id")
    sid = str(sub.get("subscription_id") or "")
    if number:
        return f"Tin Can {number}"
    return f"Tin Can line {sid[:8]}"


def _token_data(tokens: TinCanTokens) -> dict[str, Any]:
    return {
        CONF_TOKEN: tokens.token,
        CONF_TOKEN_EXPIRES: tokens.token_expires,
        CONF_REFRESH_TOKEN: tokens.refresh_token,
        CONF_REFRESH_TOKEN_EXPIRES: tokens.refresh_token_expires,
    }


class TinCanConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the Tin Can config flow."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize."""
        self._email: str | None = None
        self._device_id: str | None = None
        self._tokens: TinCanTokens | None = None
        self._subscriptions: list[dict[str, Any]] = []

    async def _async_login(
        self, email: str, password: str, device_id: str
    ) -> tuple[TinCanApiClient | None, str | None]:
        client = TinCanApiClient(async_get_clientsession(self.hass), device_id)
        try:
            await client.login(email, password)
        except TinCanAuthError:
            return None, "invalid_auth"
        except TinCanConnectionError:
            return None, "cannot_connect"
        except TinCanApiError:
            return None, "unknown"
        except Exception:
            _LOGGER.exception("Unexpected error logging in to Tin Can")
            return None, "unknown"
        return client, None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for Tin Can account credentials."""
        errors: dict[str, str] = {}
        if user_input is not None:
            email = user_input[CONF_EMAIL].strip()
            device_id = str(uuid.uuid4())
            client, error = await self._async_login(
                email, user_input[CONF_PASSWORD], device_id
            )
            if error:
                errors["base"] = error
            else:
                assert client is not None
                try:
                    subs = await client.get_subscriptions()
                except TinCanConnectionError:
                    errors["base"] = "cannot_connect"
                except TinCanAuthError:
                    errors["base"] = "invalid_auth"
                except Exception:
                    _LOGGER.exception("Unexpected error listing Tin Can subscriptions")
                    errors["base"] = "unknown"
                else:
                    subs = [s for s in subs if s.get("subscription_id")]
                    if not subs:
                        errors["base"] = "no_subscriptions"
                    else:
                        self._email = email
                        self._device_id = device_id
                        self._tokens = client.tokens
                        self._subscriptions = subs
                        if len(subs) == 1:
                            return await self._async_create(
                                str(subs[0]["subscription_id"])
                            )
                        return await self.async_step_subscription()
        return self.async_show_form(
            step_id="user", data_schema=STEP_USER_SCHEMA, errors=errors
        )

    async def async_step_subscription(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick which Tin Can line to add."""
        if user_input is not None:
            return await self._async_create(user_input[CONF_SUBSCRIPTION_ID])
        options = [
            {"value": str(s["subscription_id"]), "label": _subscription_label(s)}
            for s in self._subscriptions
        ]
        return self.async_show_form(
            step_id="subscription",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SUBSCRIPTION_ID): SelectSelector(
                        SelectSelectorConfig(
                            options=options, mode=SelectSelectorMode.DROPDOWN
                        )
                    )
                }
            ),
        )

    async def _async_create(self, subscription_id: str) -> ConfigFlowResult:
        await self.async_set_unique_id(subscription_id)
        self._abort_if_unique_id_configured()
        assert self._tokens is not None
        label = next(
            (
                _subscription_label(s)
                for s in self._subscriptions
                if str(s.get("subscription_id")) == subscription_id
            ),
            "Tin Can",
        )
        return self.async_create_entry(
            title=label,
            data={
                CONF_EMAIL: self._email,
                CONF_DEVICE_ID: self._device_id,
                CONF_SUBSCRIPTION_ID: subscription_id,
                **_token_data(self._tokens),
            },
        )

    # ---------------------------------------------------------------- reauth
    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        """Start reauthentication."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the password again."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            device_id = entry.data.get(CONF_DEVICE_ID) or str(uuid.uuid4())
            client, error = await self._async_login(
                entry.data[CONF_EMAIL], user_input[CONF_PASSWORD], device_id
            )
            if error:
                errors["base"] = error
            else:
                assert client is not None and client.tokens is not None
                return self.async_update_reload_and_abort(
                    entry,
                    data={
                        **entry.data,
                        CONF_DEVICE_ID: device_id,
                        **_token_data(client.tokens),
                    },
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR}),
            description_placeholders={"email": entry.data.get(CONF_EMAIL, "")},
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> TinCanOptionsFlow:
        """Return the options flow."""
        return TinCanOptionsFlow()


class TinCanOptionsFlow(OptionsFlowWithReload):
    """Polling interval options."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage options."""
        if user_input is not None:
            return self.async_create_entry(
                data={
                    CONF_CDR_SCAN_INTERVAL: int(user_input[CONF_CDR_SCAN_INTERVAL]),
                    CONF_STATUS_SCAN_INTERVAL: int(
                        user_input[CONF_STATUS_SCAN_INTERVAL]
                    ),
                }
            )
        options = self.config_entry.options
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_CDR_SCAN_INTERVAL,
                    default=options.get(
                        CONF_CDR_SCAN_INTERVAL, DEFAULT_CDR_SCAN_INTERVAL
                    ),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_CDR_SCAN_INTERVAL,
                        max=MAX_CDR_SCAN_INTERVAL,
                        step=1,
                        unit_of_measurement="s",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    CONF_STATUS_SCAN_INTERVAL,
                    default=options.get(
                        CONF_STATUS_SCAN_INTERVAL, DEFAULT_STATUS_SCAN_INTERVAL
                    ),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_STATUS_SCAN_INTERVAL,
                        max=MAX_STATUS_SCAN_INTERVAL,
                        step=1,
                        unit_of_measurement="s",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
