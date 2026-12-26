"""Reads the router every 30 seconds."""

from __future__ import annotations

from dataclasses import dataclass
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    DeviceInfo,
    LoginNeeded,
    NetlinkClient,
    NetlinkError,
    RouterData,
    WifiClient,
)
from .const import CONSIDER_HOME, DOMAIN, SCAN_INTERVAL

_LOGGER = logging.getLogger(__name__)

type NetlinkConfigEntry = ConfigEntry[NetlinkCoordinator]


@dataclass(slots=True)
class Reading:
    """One reading, with the speed since the reading before."""

    router: RouterData
    download: float | None
    upload: float | None


def _speed(now: int | None, before: int | None, seconds: float) -> float | None:
    """Megabits per second. None after the router started its counters again."""
    if now is None or before is None or now < before or seconds <= 0:
        return None
    return (now - before) * 8 / 1_000_000 / seconds


class NetlinkCoordinator(DataUpdateCoordinator[Reading]):
    """Hold the last reading for all entities."""

    config_entry: NetlinkConfigEntry
    info: DeviceInfo

    def __init__(
        self, hass: HomeAssistant, entry: NetlinkConfigEntry, client: NetlinkClient
    ) -> None:
        """Set up the timer."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=SCAN_INTERVAL,
        )
        self.client = client
        self.seen: dict[str, tuple[WifiClient, float]] = {}

    async def _async_setup(self) -> None:
        try:
            self.info = await self.client.info()
        except LoginNeeded as err:
            raise ConfigEntryAuthFailed("The router asks for its code") from err
        except NetlinkError as err:
            raise UpdateFailed(f"Can't read the router: {err}") from err

    async def _async_update_data(self) -> Reading:
        try:
            router = await self.client.read()
        except LoginNeeded as err:
            raise ConfigEntryAuthFailed("The router asks for its code") from err
        except NetlinkError as err:
            raise UpdateFailed(f"Can't read the router: {err}") from err
        now = dt_util.utcnow().timestamp()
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
        )

    def is_home(self, mac: str) -> bool:
        """Tell whether a device was on the Wi-Fi in the last few minutes."""
        if (seen := self.seen.get(mac)) is None:
            return False
        age = dt_util.utcnow().timestamp() - seen[1]
        return age <= CONSIDER_HOME.total_seconds()
