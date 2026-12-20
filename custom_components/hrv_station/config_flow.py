"""Config flow: discovery or host, then the 6-digit code shown on the station."""

from __future__ import annotations

from collections.abc import Mapping
import logging
import re
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.const import CONF_HOST
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .api import (
    AuthError,
    BadRequestError,
    HrvStationApi,
    HrvStationError,
    RateLimitedError,
    RefusedError,
)
from .const import (
    API_VERSION,
    CONF_KIND,
    CONF_TOKEN,
    DEVICE_NAMES,
    DOMAIN,
    KIND_HRV,
    KINDS,
    kind_of,
)

_LOGGER = logging.getLogger(__name__)

CONF_CODE = "code"
_CODE_RE = re.compile(r"^\d{6}$")


class HrvStationConfigFlow(ConfigFlow, domain=DOMAIN):
    """Find the station, show a code on it, trade the code for a token."""

    VERSION = 1

    def __init__(self) -> None:
        self._host: str | None = None
        self._device_id: str | None = None
        self._kind: str = KIND_HRV
        self._placeholders: dict[str, str] = {"reason": "", "retry_after": ""}

    @property
    def _name(self) -> str:
        """Device name shown in the flow, e.g. "Energy Monitor a1b2c3"."""
        return f"{DEVICE_NAMES[self._kind]} {self._device_id}"

    def _unsupported_kind(self, kind: str) -> ConfigFlowResult:
        return self.async_abort(
            reason="unsupported_kind", description_placeholders={"kind": kind}
        )

    def _api(self) -> HrvStationApi:
        assert self._host is not None
        return HrvStationApi(async_get_clientsession(self.hass), self._host)

    # --- discovery ------------------------------------------------------

    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> ConfigFlowResult:
        """Station (or another kind of device) announced _hrvstation._tcp."""
        if discovery_info.ip_address.version != 4:
            return self.async_abort(reason="not_ipv4")
        props = discovery_info.properties
        device_id = str(props.get("id") or "")
        if not device_id:
            return self.async_abort(reason="invalid_discovery")
        if str(props.get("api")) != str(API_VERSION):
            return self.async_abort(
                reason="unsupported_api",
                description_placeholders={"api": str(props.get("api"))},
            )
        kind = kind_of(props.get(CONF_KIND))
        if kind not in KINDS:
            return self._unsupported_kind(kind)
        self._host = str(discovery_info.ip_address)
        self._device_id = device_id
        self._kind = kind
        await self.async_set_unique_id(device_id)
        self._abort_if_unique_id_configured(updates={CONF_HOST: self._host})
        self.context["title_placeholders"] = {"name": self._name}
        return await self.async_step_zeroconf_confirm()

    async def async_step_zeroconf_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure clicked on the Discovered card: start pairing."""
        errors: dict[str, str] = {}
        if user_input is not None:
            error = await self._async_start_pairing()
            if error is None:
                return await self.async_step_pair()
            errors["base"] = error
        return self.async_show_form(
            step_id="zeroconf_confirm",
            errors=errors,
            description_placeholders={
                "name": self._name,
                "host": str(self._host),
                **self._placeholders,
            },
        )

    # --- manual ---------------------------------------------------------

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Host or IP typed by the user (mDNS blocked)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._host = user_input[CONF_HOST].strip()
            try:
                info = await self._api().get_info()
            except HrvStationError:
                errors["base"] = "cannot_connect"
            else:
                if str(info.get("api")) != str(API_VERSION):
                    return self.async_abort(
                        reason="unsupported_api",
                        description_placeholders={"api": str(info.get("api"))},
                    )
                kind = kind_of(info.get(CONF_KIND))
                if kind not in KINDS:
                    return self._unsupported_kind(kind)
                self._kind = kind
                self._device_id = str(info.get("id") or "")
                if not self._device_id:
                    errors["base"] = "cannot_connect"
                else:
                    # The user typed the IP on purpose: go on even when a
                    # Discovered card for the same station is open. HA aborts
                    # that card when this flow creates the entry.
                    await self.async_set_unique_id(
                        self._device_id, raise_on_progress=False
                    )
                    self._abort_if_unique_id_configured(updates={CONF_HOST: self._host})
                    error = await self._async_start_pairing()
                    if error is None:
                        return await self.async_step_pair()
                    errors["base"] = error
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {vol.Required(CONF_HOST, default=self._host or ""): str}
            ),
            errors=errors,
            description_placeholders=self._placeholders,
        )

    # --- pairing --------------------------------------------------------

    async def _async_start_pairing(self) -> str | None:
        """POST /pair/start. Return an error key, or None when a code is shown."""
        self._placeholders = {"reason": "", "retry_after": ""}
        try:
            await self._api().pair_start()
        except RefusedError:
            return "already_paired"
        except RateLimitedError as err:
            self._placeholders["retry_after"] = str(err.retry_after or "")
            return "locked"
        except HrvStationError:
            return "cannot_connect"
        return None

    async def async_step_pair(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the code shown on the station screen."""
        errors: dict[str, str] = {}
        if user_input is not None:
            code = str(user_input[CONF_CODE]).strip().replace(" ", "")
            if not _CODE_RE.match(code):
                errors["base"] = "invalid_code_format"
            else:
                try:
                    token = await self._api().pair_finish(code)
                except AuthError as err:
                    self._placeholders["reason"] = err.reason
                    errors["base"] = "wrong_code"
                except RateLimitedError as err:
                    self._placeholders["retry_after"] = str(err.retry_after or "")
                    errors["base"] = "locked"
                except RefusedError:
                    # No code on screen (expired or cancelled): show a new one.
                    error = await self._async_start_pairing()
                    errors["base"] = error or "code_expired"
                except BadRequestError:
                    errors["base"] = "invalid_code_format"
                except HrvStationError:
                    errors["base"] = "cannot_connect"
                else:
                    return self._async_finish(token)
        return self.async_show_form(
            step_id="pair",
            data_schema=vol.Schema({vol.Required(CONF_CODE): str}),
            errors=errors,
            description_placeholders=self._placeholders,
        )

    def _async_finish(self, token: str) -> ConfigFlowResult:
        _LOGGER.debug("Paired with station %s", self._device_id)
        if self.source == SOURCE_REAUTH:
            return self.async_update_reload_and_abort(
                self._get_reauth_entry(),
                data_updates={CONF_HOST: self._host, CONF_TOKEN: token},
            )
        return self.async_create_entry(
            title=DEVICE_NAMES[self._kind],
            data={CONF_HOST: self._host, CONF_TOKEN: token, CONF_KIND: self._kind},
        )

    # --- reauth (401) ---------------------------------------------------

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """The station answered 401: pair again, keep the entities."""
        self._host = entry_data[CONF_HOST]
        self._device_id = self._get_reauth_entry().unique_id
        self._kind = kind_of(entry_data.get(CONF_KIND))
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm, then show a new code on the station."""
        errors: dict[str, str] = {}
        if user_input is not None:
            error = await self._async_start_pairing()
            if error is None:
                return await self.async_step_pair()
            errors["base"] = error
        return self.async_show_form(
            step_id="reauth_confirm",
            errors=errors,
            description_placeholders={"host": str(self._host), **self._placeholders},
        )

    # --- reconfigure (new host by hand) ---------------------------------

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the station's host or IP."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            self._host = user_input[CONF_HOST].strip()
            try:
                info = await self._api().get_info()
            except HrvStationError:
                errors["base"] = "cannot_connect"
            else:
                if str(info.get("id")) != entry.unique_id:
                    return self.async_abort(reason="wrong_device")
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_HOST: self._host}
                )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {vol.Required(CONF_HOST, default=entry.data[CONF_HOST]): str}
            ),
            errors=errors,
        )
