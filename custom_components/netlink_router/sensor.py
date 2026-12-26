"""Fibre, speed, data and Wi-Fi sensors."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfDataRate,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfInformation,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import NetlinkConfigEntry, NetlinkCoordinator, Reading
from .entity import NetlinkEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class NetlinkSensorDescription(SensorEntityDescription):
    """A sensor and where its value comes from."""

    value: Callable[[Reading], float | int | str | None]


def _power(key: str, value: Callable[[Reading], float | None]) -> Any:
    return NetlinkSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        suggested_display_precision=1,
        value=value,
    )


def _speed(key: str, value: Callable[[Reading], float | None]) -> Any:
    return NetlinkSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.DATA_RATE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfDataRate.MEGABITS_PER_SECOND,
        suggested_display_precision=1,
        value=value,
    )


def _data(key: str, value: Callable[[Reading], int | None]) -> Any:
    return NetlinkSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.DATA_SIZE,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        suggested_unit_of_measurement=UnitOfInformation.GIGABYTES,
        suggested_display_precision=1,
        value=value,
    )


SENSORS: tuple[NetlinkSensorDescription, ...] = (
    _power("fibre_signal_received", lambda d: d.router.received_power),
    _power("fibre_signal_sent", lambda d: d.router.sent_power),
    _speed("download_speed", lambda d: d.download),
    _speed("upload_speed", lambda d: d.upload),
    _data("downloaded", lambda d: d.router.received_bytes),
    _data("uploaded", lambda d: d.router.sent_bytes),
    NetlinkSensorDescription(
        key="wifi_devices",
        translation_key="wifi_devices",
        state_class=SensorStateClass.MEASUREMENT,
        value=lambda d: len(d.router.clients),
    ),
    NetlinkSensorDescription(
        key="fibre_temperature",
        translation_key="fibre_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=0,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda d: d.router.temperature,
    ),
    NetlinkSensorDescription(
        key="fibre_errors",
        translation_key="fibre_errors",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda d: d.router.errors,
    ),
    NetlinkSensorDescription(
        key="fibre_lost_frames",
        translation_key="fibre_lost_frames",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda d: d.router.lost_frames,
    ),
    NetlinkSensorDescription(
        key="fibre_voltage",
        translation_key="fibre_voltage",
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        suggested_display_precision=2,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda d: d.router.voltage,
    ),
    NetlinkSensorDescription(
        key="fibre_laser_current",
        translation_key="fibre_laser_current",
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfElectricCurrent.MILLIAMPERE,
        suggested_display_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda d: d.router.laser_current,
    ),
    NetlinkSensorDescription(
        key="public_ip",
        translation_key="public_ip",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda d: d.router.ip_address,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NetlinkConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors of the router."""
    coordinator = entry.runtime_data
    router = coordinator.data.router
    async_add_entities(
        [
            *(NetlinkSensor(coordinator, description) for description in SENSORS),
            *(NetlinkWifiSensor(coordinator, band) for band in router.networks),
            *(NetlinkPortSpeed(coordinator, number) for number in router.ports),
        ]
    )


class NetlinkSensor(NetlinkEntity, SensorEntity):
    """A sensor with one value."""

    entity_description: NetlinkSensorDescription

    def __init__(
        self, coordinator: NetlinkCoordinator, description: NetlinkSensorDescription
    ) -> None:
        """Remember which value to show."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | int | str | None:
        """Return the value."""
        return self.entity_description.value(self.coordinator.data)


class NetlinkWifiSensor(NetlinkEntity, SensorEntity):
    """The name of a Wi-Fi network."""

    def __init__(self, coordinator: NetlinkCoordinator, band: str) -> None:
        """Remember the band."""
        key = "wifi_2_4_ghz" if band == "2.4 GHz" else "wifi_5_ghz"
        super().__init__(coordinator, key)
        self._attr_translation_key = key
        self._band = band

    @property
    def available(self) -> bool:
        """Unavailable when the router no longer lists this band."""
        return super().available and self._band in self.coordinator.data.router.networks

    @property
    def native_value(self) -> str:
        """Return the name that the router broadcasts."""
        return self.coordinator.data.router.networks[self._band].name

    @property
    def extra_state_attributes(self) -> Mapping[str, Any]:
        """Return the channel, and whether the Wi-Fi is on."""
        network = self.coordinator.data.router.networks[self._band]
        return {"on": network.on, "channel": network.channel}


class NetlinkPortSpeed(NetlinkEntity, SensorEntity):
    """The cable speed of a LAN port."""

    _attr_translation_key = "lan_port_speed"
    _attr_device_class = SensorDeviceClass.DATA_RATE
    _attr_native_unit_of_measurement = UnitOfDataRate.MEGABITS_PER_SECOND
    _attr_suggested_display_precision = 0
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: NetlinkCoordinator, number: int) -> None:
        """Remember the number of the port."""
        super().__init__(coordinator, f"lan_{number}_speed")
        self._attr_translation_placeholders = {"number": str(number)}
        self._number = number

    @property
    def native_value(self) -> int | None:
        """Return the speed, or nothing without a cable."""
        port = self.coordinator.data.router.ports.get(self._number)
        return port.speed if port else None
