"""Reads the LAN ports every 5 seconds, and the rest every 30 seconds."""

from __future__ import annotations

from collections.abc import Awaitable
from dataclasses import dataclass, replace
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    DeviceInfo,
    LoginNeeded,
    NetlinkClient,
    NetlinkError,
    RouterData,
    Settings,
    WifiClient,
)
from .const import (
    CONF_CONTROL,
    CONSIDER_HOME,
    DOMAIN,
    PORT_INTERVAL,
    SCAN_INTERVAL,
    SETTINGS_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

type NetlinkConfigEntry = ConfigEntry[NetlinkCoordinator]


@dataclass(slots=True)
class Reading:
    """One reading, with the speed since the reading before."""

    router: RouterData
    download: float | None
    upload: float | None
    settings: Settings | None = None


def _speed(now: int | None, before: int | None, seconds: float) -> float | None:
    """Megabits per second. None after the router started its counters again."""
    if now is None or before is None or now < before or seconds <= 0:
        return None
    return (now - before) * 8 / 1_000_000 / seconds


class NetlinkCoordinator(DataUpdateCoordinator[Reading]):
    """Hold the last reading for all entities."""

    config_entry: NetlinkConfigEntry
    info: DeviceInfo
    platforms: list[Platform]

    def __init__(
        self, hass: HomeAssistant, entry: NetlinkConfigEntry, client: NetlinkClient
    ) -> None:
        """Set up the timer."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=PORT_INTERVAL,
        )
        self.client = client
        self.seen: dict[str, tuple[WifiClient, float]] = {}
        self.control: bool = entry.options.get(CONF_CONTROL, False)
        self._full_at = 0.0
        self._settings_at = 0.0
        self._settings: Settings | None = None

    async def _async_setup(self) -> None:
        try:
            self.info = await self.client.info()
        except LoginNeeded as err:
            raise ConfigEntryAuthFailed("The router asks for its code") from err
        except NetlinkError as err:
            raise UpdateFailed(f"Can't read the router: {err}") from err

    async def _async_update_data(self) -> Reading:
        now = dt_util.utcnow().timestamp()
        full = (
            not self.data
            or not self.last_update_success
            or now - self._full_at >= SCAN_INTERVAL.total_seconds() - 1
        )
        try:
            if not full:
                ports = await self.client.ports()
                return replace(self.data, router=replace(self.data.router, ports=ports))
            router = await self.client.read()
            if self.control and (
                now - self._settings_at >= SETTINGS_INTERVAL.total_seconds()
            ):
                self._settings = await self.client.settings()
                self._settings_at = now
        except LoginNeeded as err:
            raise ConfigEntryAuthFailed("The router asks for its code") from err
        except NetlinkError as err:
            raise UpdateFailed(f"Can't read the router: {err}") from err
        self._full_at = now
        for mac, client in router.clients.items():
            self.seen[mac] = (client, now)
        before = self.data.router if self.data else None
        seconds = router.read_at - before.read_at if before else 0
        return Reading(
            router=router,
            download=_speed(
                router.received_bytes, before and before.received_bytes, seconds
            ),
            upload=_speed(router.sent_bytes, before and before.sent_bytes, seconds),
            settings=self._settings,
        )

    async def async_change(self, change: Awaitable[None]) -> None:
        """Send one change to the router, then read everything again."""
        try:
            await change
        except LoginNeeded as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="code_needed"
            ) from err
        except NetlinkError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="change_failed",
                translation_placeholders={"reason": str(err)},
            ) from err
        finally:
            self._full_at = self._settings_at = 0.0
            await self.async_refresh()

    def is_home(self, mac: str) -> bool:
        """Tell whether a device was on the Wi-Fi in the last few minutes."""
        if (seen := self.seen.get(mac)) is None:
            return False
        age = dt_util.utcnow().timestamp() - seen[1]
        return age <= CONSIDER_HOME.total_seconds()
