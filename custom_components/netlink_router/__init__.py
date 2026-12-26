"""Netlink fibre routers in Home Assistant."""

from __future__ import annotations

from homeassistant.const import CONF_HOST, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import NetlinkClient
from .coordinator import NetlinkConfigEntry, NetlinkCoordinator

PLATFORMS = [Platform.BINARY_SENSOR, Platform.DEVICE_TRACKER, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: NetlinkConfigEntry) -> bool:
    """Start reading one router."""
    client = NetlinkClient(async_get_clientsession(hass), entry.data[CONF_HOST])
    coordinator = NetlinkCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: NetlinkConfigEntry) -> bool:
    """Stop reading the router."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
