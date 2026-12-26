"""A report for bug messages, without private details."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import NetlinkConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: NetlinkConfigEntry
) -> dict[str, Any]:
    """Return only values that say nothing about the home or its people."""
    coordinator = entry.runtime_data
    reading, info = coordinator.data, coordinator.info
    router = reading.router
    return {
        "model": info.model,
        "hardware": info.hardware,
        "firmware": info.firmware,
        "last_update_success": coordinator.last_update_success,
        "fibre_connected": router.fibre_connected,
        "received_power": router.received_power,
        "sent_power": router.sent_power,
        "temperature": router.temperature,
        "errors": router.errors,
        "internet": router.internet,
        "has_byte_counters": router.received_bytes is not None,
        "ports": {n: [p.connected, p.speed] for n, p in router.ports.items()},
        "wifi": {b: [n.on, n.channel] for b, n in router.networks.items()},
        "wifi_devices": len(router.clients),
        "wifi_devices_with_name": sum(bool(c.name) for c in router.clients.values()),
    }
