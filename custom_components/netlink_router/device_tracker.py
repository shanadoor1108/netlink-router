"""Which Wi-Fi devices are at home."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.components.device_tracker import ScannerEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import NetlinkConfigEntry, NetlinkCoordinator

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NetlinkConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a tracker for each Wi-Fi device, now and when a new one joins."""
    coordinator = entry.runtime_data
    base = entry.unique_id or entry.entry_id
    # Devices that are away right now stay in the list after a restart.
    known = {
        x.unique_id.removeprefix(f"{base}_"): x.original_name
        for x in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if x.domain == "device_tracker"
    }
    async_add_entities(
        NetlinkTracker(coordinator, base, mac, name) for mac, name in known.items()
    )

    @callback
    def add_new() -> None:
        new = [mac for mac in coordinator.data.router.clients if mac not in known]
        known.update(dict.fromkeys(new))
        if new:
            async_add_entities(
                NetlinkTracker(coordinator, base, mac, None) for mac in new
            )

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))


class NetlinkTracker(CoordinatorEntity[NetlinkCoordinator], ScannerEntity):
    """One Wi-Fi device."""

    def __init__(
        self, coordinator: NetlinkCoordinator, base: str, mac: str, name: str | None
    ) -> None:
        """Remember the address of the device."""
        super().__init__(coordinator)
        self._mac = mac
        self._unique_id = f"{base}_{mac}"
        seen = coordinator.seen.get(mac)
        self._attr_name = (seen and seen[0].name) or name or mac

    @property
    def unique_id(self) -> str:
        """Return an ID that also works with two routers."""
        return self._unique_id

    @property
    def entity_registry_enabled_default(self) -> bool:
        """Show the devices without another step."""
        return True

    @property
    def is_connected(self) -> bool:
        """Return true when the device is on the Wi-Fi."""
        return self.coordinator.is_home(self._mac)

    @property
    def mac_address(self) -> str:
        """Return the MAC address."""
        return self._mac

    @property
    def ip_address(self) -> str | None:
        """Return the last known IP address."""
        seen = self.coordinator.seen.get(self._mac)
        return seen[0].ip if seen else None

    @property
    def hostname(self) -> str | None:
        """Return the name that the device gave to the router."""
        seen = self.coordinator.seen.get(self._mac)
        return seen[0].name if seen else None

    @property
    def extra_state_attributes(self) -> Mapping[str, Any]:
        """Return the Wi-Fi signal while the device is connected."""
        client = self.coordinator.data.router.clients.get(self._mac)
        return {"signal_dbm": client.signal} if client else {}
