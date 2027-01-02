"""Add a router, and log in again when it asks for a new code."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    CodeTooOld,
    LoginForm,
    LoginRefused,
    NetlinkClient,
    NetlinkError,
    NotNetlink,
    home_address,
)
from .const import (
    CONF_AUTO,
    CONF_CODE,
    CONF_CONTROL,
    DEFAULT_HOST,
    DEFAULT_USERNAME,
    DOMAIN,
)
from .coordinator import NetlinkConfigEntry

PASSWORD = TextSelector(
    TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
)
CODE = TextSelector(TextSelectorConfig(autocomplete="off"))


class NetlinkConfigFlow(ConfigFlow, domain=DOMAIN):
    """Ask for the address, the login and the code."""

    VERSION = 1

    def __init__(self) -> None:
        """Start without a login page."""
        self._data: dict[str, Any] = {}
        self._form: LoginForm | None = None
        self._auto = False

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: NetlinkConfigEntry) -> NetlinkOptions:
        """Return the page to allow changes."""
        return NetlinkOptions()

    def _client(self) -> NetlinkClient:
        return NetlinkClient(async_get_clientsession(self.hass), self._data[CONF_HOST])

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask where the router is, and for its username and password."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if (host := home_address(user_input[CONF_HOST])) is None:
                errors[CONF_HOST] = "invalid_host"
            else:
                self._async_abort_entries_match({CONF_HOST: host})
                self._auto = user_input.get(CONF_AUTO, False)
                self._data = {
                    CONF_HOST: host,
                    CONF_USERNAME: user_input[CONF_USERNAME],
                    CONF_PASSWORD: user_input[CONF_PASSWORD],
                }
                if self._auto:
                    if not (errors := await self._login_by_itself()):
                        return await self._create()
                elif not (errors := await self._open_login()):
                    return await self.async_step_code()
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_HOST, default=DEFAULT_HOST): str,
                        vol.Required(CONF_USERNAME, default=DEFAULT_USERNAME): str,
                        vol.Required(CONF_PASSWORD): PASSWORD,
                        vol.Optional(CONF_AUTO, default=False): BooleanSelector(),
                    }
                ),
                user_input,
            ),
            errors=errors,
        )

    async def async_step_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the code of the router and let the person type it."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if not (errors := await self._login(user_input[CONF_CODE])):
                return await self._create()
            if errors["base"] == "login_refused":
                # The username or password may be wrong too.
                return self.async_show_form(
                    step_id="user",
                    data_schema=self.add_suggested_values_to_schema(
                        vol.Schema(
                            {
                                vol.Required(CONF_HOST): str,
                                vol.Required(CONF_USERNAME): str,
                                vol.Required(CONF_PASSWORD): PASSWORD,
                                vol.Optional(
                                    CONF_AUTO, default=False
                                ): BooleanSelector(),
                            }
                        ),
                        {k: v for k, v in self._data.items() if k != CONF_PASSWORD},
                    ),
                    errors=errors,
                )
        return self.async_show_form(
            step_id="code",
            data_schema=vol.Schema({vol.Required(CONF_CODE): CODE}),
            description_placeholders={"code": self._form.code if self._form else ""},
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """The router ended the login."""
        self._data = dict(entry_data)
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the new code. The saved login is filled in."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            self._data[CONF_USERNAME] = user_input[CONF_USERNAME]
            if password := user_input.get(CONF_PASSWORD):
                self._data[CONF_PASSWORD] = password
            self._auto = user_input.get(CONF_AUTO, False)
            if self._auto:
                errors = await self._login_by_itself()
            elif self._form is None:
                # The router did not answer before, so there was no code to type.
                errors = await self._open_login()
                if not errors:
                    errors = {"base": "type_code"}
            else:
                errors = await self._login(user_input.get(CONF_CODE, ""))
            if not errors:
                try:
                    serial = (await self._client().info()).serial
                except NetlinkError:
                    serial = ""
                if serial and entry.unique_id not in (None, serial):
                    return self.async_abort(reason="wrong_device")
                return self.async_update_reload_and_abort(
                    entry,
                    data=self._data,
                    options={**entry.options, CONF_AUTO: self._auto},
                )
        else:
            self._auto = entry.options.get(CONF_AUTO, False)
            errors = await self._open_login()
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_USERNAME, default=self._data[CONF_USERNAME]): str,
                    vol.Optional(CONF_PASSWORD): PASSWORD,
                    vol.Optional(CONF_CODE): CODE,
                    vol.Optional(CONF_AUTO, default=self._auto): BooleanSelector(),
                }
            ),
            description_placeholders={"code": self._form.code if self._form else "-"},
            errors=errors,
        )

    async def _open_login(self) -> dict[str, str]:
        """Get a login page with a code. Returns the errors to show."""
        self._form = None
        try:
            self._form = await self._client().login_form()
        except NotNetlink:
            return {"base": "not_netlink"}
        except NetlinkError:
            return {"base": "cannot_connect"}
        return {}

    async def _login_by_itself(self) -> dict[str, str]:
        """Log in without asking for the code. The person ticked that."""
        try:
            await self._client().login_by_itself(
                self._data[CONF_USERNAME], self._data[CONF_PASSWORD]
            )
        except NotNetlink:
            return {"base": "not_netlink"}
        except LoginRefused:
            return await self._open_login() or {"base": "login_refused"}
        except NetlinkError:
            return {"base": "cannot_connect"}
        return {}

    async def _login(self, code: str) -> dict[str, str]:
        """Send the typed code. After a refusal the next code is ready."""
        if self._form is None:
            return await self._open_login() or {"base": "type_code"}
        try:
            await self._client().login(
                self._data[CONF_USERNAME],
                self._data[CONF_PASSWORD],
                self._form,
                code.strip(),
            )
        except CodeTooOld:
            return await self._open_login() or {"base": "code_too_old"}
        except LoginRefused:
            return await self._open_login() or {"base": "login_refused"}
        except NetlinkError:
            return await self._open_login() or {"base": "cannot_connect"}
        return {}

    async def _create(self) -> ConfigFlowResult:
        try:
            info = await self._client().info()
        except NetlinkError:
            return self.async_abort(reason="cannot_connect")
        if info.serial:
            await self.async_set_unique_id(info.serial)
            self._abort_if_unique_id_configured(
                updates={CONF_HOST: self._data[CONF_HOST]}
            )
        return self.async_create_entry(
            title="Netlink router",
            data=self._data,
            options={CONF_AUTO: True} if self._auto else {},
        )


class NetlinkOptions(OptionsFlowWithReload):
    """Log in by itself, and allow changes. Both off until a person turns them on."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the two options."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        options = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        name, default=options.get(name, False)
                    ): BooleanSelector()
                    for name in (CONF_AUTO, CONF_CONTROL)
                }
            ),
        )
