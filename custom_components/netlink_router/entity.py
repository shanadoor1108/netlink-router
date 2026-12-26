"""What all entities of the router share."""

from __future__ import annotations

from homeassistant.const import CONF_HOST
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import NetlinkCoordinator


class NetlinkEntity(CoordinatorEntity[NetlinkCoordinator]):
    """An entity that belongs to the router."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: NetlinkCoordinator, key: str) -> None:
        """Join the entity to the device of the router."""
        super().__init__(coordinator)
        entry, info = coordinator.config_entry, coordinator.info
        base = entry.unique_id or entry.entry_id
        self._attr_unique_id = f"{base}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, base)},
            name="Netlink router",
            manufacturer="Netlink",
            model=info.model or None,
            hw_version=info.hardware or None,
            sw_version=info.firmware or None,
            configuration_url=f"http://{entry.data[CONF_HOST]}",
        )
