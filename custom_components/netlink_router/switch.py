"""Wi-Fi, protection and blocked devices."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .advanced import NetlinkAdvanced
from .api import Settings
from .coordinator import (
    NetlinkConfigEntry,
    NetlinkCoordinator,
    keep_home_assistant_online,
)
from .entity import NetlinkEntity

PARALLEL_UPDATES = 1
BLOCK = "block_"


@dataclass(frozen=True, kw_only=True)
class NetlinkSwitchDescription(SwitchEntityDescription):
    """A setting, and how to read and change it."""

    value: Callable[[Settings], bool | None]
    change: Callable[[NetlinkAdvanced, bool], Awaitable[None]]


SWITCHES: tuple[NetlinkSwitchDescription, ...] = (
    NetlinkSwitchDescription(
        key="upnp",
        translation_key="upnp",
        entity_category=EntityCategory.CONFIG,
        value=lambda s: s.upnp,
        change=lambda client, on: client.set_upnp(on),
    ),
    NetlinkSwitchDescription(
        key="attack_protection",
        translation_key="attack_protection",
        entity_category=EntityCategory.CONFIG,
        value=lambda s: s.attack_protection,
        change=lambda client, on: client.set_attack_protection(on),
    ),
    NetlinkSwitchDescription(
        key="firewall_high",
        translation_key="firewall_high",
        entity_category=EntityCategory.CONFIG,
        value=lambda s: s.firewall_high,
        change=lambda client, on: client.set_firewall_high(on),
    ),
    NetlinkSwitchDescription(
        key="daily_restart",
        translation_key="daily_restart",
        entity_category=EntityCategory.CONFIG,
        value=lambda s: s.daily_restart,
        change=lambda client, on: client.set_daily_restart(on),
    ),
    NetlinkSwitchDescription(
        key="dynamic_dns",
        translation_key="dynamic_dns",
        entity_category=EntityCategory.CONFIG,
        value=lambda s: s.dynamic_dns,
        change=lambda client, on: client.set_dynamic_dns(on),
    ),
    NetlinkSwitchDescription(
        key="address_blocking",
        translation_key="address_blocking",
        entity_category=EntityCategory.CONFIG,
        value=lambda s: s.address_blocking,
        change=lambda client, on: client.set_address_blocking(on),
    ),
    NetlinkSwitchDescription(
        key="website_blocking",
        translation_key="website_blocking",
        entity_category=EntityCategory.CONFIG,
        value=lambda s: s.website_blocking,
        change=lambda client, on: client.set_website_blocking(on),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NetlinkConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the switches that this router has."""
    coordinator = entry.runtime_data
    settings = coordinator.data.settings or Settings()
    async_add_entities(
        [
            *(
                NetlinkWifiSwitch(coordinator, b)
                for b in coordinator.data.router.networks
            ),
            *(
                NetlinkSetting(coordinator, description)
                for description in SWITCHES
                if description.value(settings) is not None
            ),
        ]
    )
    if settings.mac_filter is None:
        return
    # A blocked device leaves the Wi-Fi list, but its switch must stay.
    start = f"{entry.unique_id or entry.entry_id}_{BLOCK}"
    known = {
        x.unique_id.removeprefix(start): x.original_name
        for x in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if x.domain == "switch" and x.unique_id.startswith(start)
    }
    async_add_entities(
        NetlinkBlock(coordinator, mac, name) for mac, name in known.items()
    )

    @callback
    def add_new() -> None:
        new = [mac for mac in coordinator.data.router.clients if mac not in known]
        known.update(dict.fromkeys(new))
        if new:
            async_add_entities(NetlinkBlock(coordinator, mac, None) for mac in new)

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))


class NetlinkSwitch(NetlinkEntity, SwitchEntity):
    """What all switches share."""

    async def _change(self, on: bool) -> None:
        raise NotImplementedError

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn it on."""
        await self._change(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn it off."""
        await self._change(False)


class NetlinkSetting(NetlinkSwitch):
    """A setting of the router."""

    entity_description: NetlinkSwitchDescription

    def __init__(
        self, coordinator: NetlinkCoordinator, description: NetlinkSwitchDescription
    ) -> None:
        """Remember which setting it is."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        """Return the setting that the router shows."""
        settings = self.coordinator.data.settings
        return self.entity_description.value(settings) if settings else None

    async def _change(self, on: bool) -> None:
        change = self.entity_description.change(self.coordinator.client, on)
        await self.coordinator.async_change(change)


class NetlinkWifiSwitch(NetlinkSwitch):
    """One Wi-Fi."""

    def __init__(self, coordinator: NetlinkCoordinator, band: str) -> None:
        """Remember the band."""
        key = "wifi_2_4_ghz" if band == "2.4 GHz" else "wifi_5_ghz"
        super().__init__(coordinator, f"{key}_switch")
        self._attr_translation_key = key
        self._band = band

    @property
    def is_on(self) -> bool | None:
        """Return true when the Wi-Fi is on."""
        found = self.coordinator.data.router.networks.get(self._band)
        return found.on if found else None

    async def _change(self, on: bool) -> None:
        if not on:
            await keep_home_assistant_online(self.coordinator)
        await self.coordinator.async_change(
            self.coordinator.client.set_wifi(self._band, on)
        )


class NetlinkBlock(NetlinkSwitch):
    """Block one device. Turned off in the list of entities at first."""

    _attr_translation_key = "block"
    _attr_entity_registry_enabled_default = False

    def __init__(
        self, coordinator: NetlinkCoordinator, mac: str, name: str | None
    ) -> None:
        """Remember the device."""
        super().__init__(coordinator, f"{BLOCK}{mac}")
        self._mac = mac
        seen = coordinator.seen.get(mac)
        if (seen is None or not seen[0].name) and name:
            self._attr_name = name
        else:
            label = (seen and seen[0].name) or mac
            self._attr_translation_placeholders = {"device": label}

    @property
    def available(self) -> bool:
        """Only a black list that is turned on can be used."""
        settings = self.coordinator.data.settings
        usable = settings and settings.mac_filter and settings.mac_filter.usable
        return super().available and bool(usable)

    @property
    def is_on(self) -> bool | None:
        """Return true when the device is blocked."""
        settings = self.coordinator.data.settings
        if settings is None or settings.mac_filter is None:
            return None
        return bool(settings.mac_filter.of(self._mac))

    async def _change(self, on: bool) -> None:
        if on:
            await keep_home_assistant_online(self.coordinator, mac=self._mac)
        await self.coordinator.async_change(
            self.coordinator.client.set_blocked(self._mac, on)
        )
