"""Internet, fibre and LAN port status."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import NetlinkConfigEntry, NetlinkCoordinator
from .entity import NetlinkEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NetlinkConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the status of the internet, the fibre and each LAN port."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            NetlinkInternet(coordinator, "internet"),
            NetlinkFibre(coordinator, "fibre"),
            *(NetlinkPort(coordinator, n) for n in coordinator.data.router.ports),
        ]
    )


class NetlinkConnection(NetlinkEntity, BinarySensorEntity):
    """Something that is connected or not."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, coordinator: NetlinkCoordinator, key: str) -> None:
        """Set the name."""
        super().__init__(coordinator, key)
        self._attr_translation_key = key


class NetlinkInternet(NetlinkConnection):
    """The internet connection."""

    @property
    def is_on(self) -> bool | None:
        """Return true when the internet is connected."""
        return self.coordinator.data.router.internet


class NetlinkFibre(NetlinkConnection):
    """The fibre connection."""

    @property
    def is_on(self) -> bool:
        """Return true when the provider sees the router."""
        return self.coordinator.data.router.fibre_connected


class NetlinkPort(NetlinkConnection):
    """A LAN port."""

    def __init__(self, coordinator: NetlinkCoordinator, number: int) -> None:
        """Remember the number of the port."""
        super().__init__(coordinator, f"lan_{number}")
        self._attr_translation_key = "lan_port"
        self._attr_translation_placeholders = {"number": str(number)}
        self._number = number

    @property
    def is_on(self) -> bool | None:
        """Return true when a cable is connected."""
        port = self.coordinator.data.router.ports.get(self._number)
        return port.connected if port else None
