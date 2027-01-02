"""Actions for everything that needs more than a switch."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .advanced import BLOCK_PROTOCOLS, DDNS, PROTOCOLS, NetlinkAdvanced
from .api import LoginNeeded, NetlinkError
from .const import DOMAIN
from .coordinator import NetlinkCoordinator, keep_home_assistant_online

ENTRY = "config_entry_id"
PORT = vol.All(vol.Coerce(int), vol.Range(min=1, max=65535))
# A single port may come in as a number.
PORTS = vol.All(vol.Any(int, str), vol.Coerce(str))

type Change = Callable[[NetlinkAdvanced, ServiceCall], Awaitable[None]]

ACTIONS: dict[str, tuple[dict[vol.Marker, object], Change]] = {
    "set_dns": (
        {vol.Optional("servers", default=[]): vol.All(cv.ensure_list, [cv.string])},
        lambda client, call: client.set_dns(call.data["servers"]),
    ),
    "add_fixed_address": (
        {vol.Required("mac"): cv.string, vol.Required("ip"): cv.string},
        lambda client, call: client.add_fixed_address(
            call.data["mac"], call.data["ip"]
        ),
    ),
    "remove_fixed_address": (
        {vol.Required("mac"): cv.string},
        lambda client, call: client.remove_fixed_address(call.data["mac"]),
    ),
    "add_port_forward": (
        {
            vol.Optional("name", default=""): cv.string,
            vol.Required("port"): PORTS,
            vol.Optional("protocol", default="tcp"): vol.In(list(PROTOCOLS)),
            vol.Required("ip"): cv.string,
            vol.Optional("to_port"): PORT,
        },
        lambda client, call: client.add_port_forward(
            call.data["name"],
            call.data["port"],
            call.data["protocol"],
            call.data["ip"],
            call.data.get("to_port"),
        ),
    ),
    "remove_port_forward": (
        {
            vol.Required("port"): PORTS,
            vol.Optional("protocol"): vol.In(list(PROTOCOLS)),
        },
        lambda client, call: client.remove_port_forward(
            call.data["port"], call.data.get("protocol")
        ),
    ),
    "add_dynamic_dns": (
        {
            vol.Required("service"): vol.In(list(DDNS)),
            vol.Required("hostname"): cv.string,
            vol.Required("username"): cv.string,
            vol.Required("password"): cv.string,
        },
        lambda client, call: client.add_dynamic_dns(
            call.data["service"],
            call.data["hostname"],
            call.data["username"],
            call.data["password"],
        ),
    ),
    "remove_dynamic_dns": (
        {vol.Required("hostname"): cv.string},
        lambda client, call: client.remove_dynamic_dns(call.data["hostname"]),
    ),
    "block_address": (
        {
            vol.Required("ip"): cv.string,
            vol.Optional("protocol", default="any"): vol.In(list(BLOCK_PROTOCOLS)),
            vol.Optional("port"): PORTS,
        },
        lambda client, call: client.block_address(
            call.data["ip"], call.data["protocol"], call.data.get("port")
        ),
    ),
    "unblock_address": (
        {vol.Required("ip"): cv.string},
        lambda client, call: client.unblock_address(call.data["ip"]),
    ),
    "block_website": (
        {vol.Required("website"): cv.string},
        lambda client, call: client.block_website(call.data["website"]),
    ),
    "unblock_website": (
        {vol.Required("website"): cv.string},
        lambda client, call: client.unblock_website(call.data["website"]),
    ),
    "set_wifi": (
        {
            vol.Required("band"): vol.In(["2.4 GHz", "5 GHz"]),
            vol.Optional("name"): cv.string,
            vol.Optional("password"): cv.string,
        },
        lambda client, call: client.set_wifi_login(
            call.data["band"], call.data.get("name"), call.data.get("password")
        ),
    ),
}


def _coordinator(hass: HomeAssistant, call: ServiceCall) -> NetlinkCoordinator:
    """Return the chosen router, or the only one."""
    entries = [
        e
        for e in hass.config_entries.async_entries(DOMAIN)
        if call.data.get(ENTRY) in (None, e.entry_id)
    ]
    if len(entries) != 1:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="choose_router"
        )
    entry = entries[0]
    if entry.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="not_ready"
        )
    coordinator: NetlinkCoordinator = entry.runtime_data
    if not coordinator.control:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="changes_off"
        )
    return coordinator


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Add the actions once, for all routers."""

    async def change(call: ServiceCall) -> None:
        coordinator = _coordinator(hass, call)
        if call.service == "set_wifi":
            await keep_home_assistant_online(coordinator)
        if call.service == "block_address":
            await keep_home_assistant_online(coordinator, ip=call.data["ip"].strip())
        await coordinator.async_change(
            ACTIONS[call.service][1](coordinator.client, call)
        )

    async def read(call: ServiceCall) -> ServiceResponse:
        coordinator = _coordinator(hass, call)
        try:
            await coordinator.async_log_in_if_needed()
            return await coordinator.client.overview()
        except LoginNeeded as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="code_needed"
            ) from err
        except NetlinkError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="read_failed",
                translation_placeholders={"reason": str(err)},
            ) from err

    entry = {vol.Optional(ENTRY): cv.string}
    for name, (fields, _) in ACTIONS.items():
        hass.services.async_register(
            DOMAIN, name, change, schema=vol.Schema({**entry, **fields})
        )
    hass.services.async_register(
        DOMAIN,
        "get_settings",
        read,
        schema=vol.Schema(entry),
        supports_response=SupportsResponse.ONLY,
    )
