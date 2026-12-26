"""Netlink fibre routers in Home Assistant."""

from __future__ import annotations

from homeassistant.const import CONF_HOST, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import NetlinkClient
from .const import CONF_CONTROL
from .coordinator import NetlinkConfigEntry, NetlinkCoordinator

PLATFORMS = [Platform.BINARY_SENSOR, Platform.DEVICE_TRACKER, Platform.SENSOR]
CONTROLS = [Platform.BUTTON, Platform.SWITCH]


async def async_setup_entry(hass: HomeAssistant, entry: NetlinkConfigEntry) -> bool:
    """Start reading one router."""
    client = NetlinkClient(async_get_clientsession(hass), entry.data[CONF_HOST])
    coordinator = NetlinkCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    allowed = entry.options.get(CONF_CONTROL, False)
    coordinator.platforms = PLATFORMS + CONTROLS if allowed else PLATFORMS
    if not allowed:
        # Changes were turned off again: don't leave dead buttons behind.
        registry = er.async_get(hass)
        for known in er.async_entries_for_config_entry(registry, entry.entry_id):
            if known.domain in CONTROLS:
                registry.async_remove(known.entity_id)
    await hass.config_entries.async_forward_entry_setups(entry, coordinator.platforms)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: NetlinkConfigEntry) -> bool:
    """Stop reading the router."""
    platforms = entry.runtime_data.platforms
    return await hass.config_entries.async_unload_platforms(entry, platforms)
