"""What the integration shows."""

from datetime import timedelta
import json

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.netlink_router.const import DOMAIN
from custom_components.netlink_router.diagnostics import (
    async_get_config_entry_diagnostics,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .conftest import PASSWORD, mac

S = "sensor.netlink_router_"
B = "binary_sensor.netlink_router_"


@pytest.fixture
async def entry(hass, router):
    """Add a router that is logged in."""
    router.inside = True
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=router.serial,
        data={"host": router.host, "username": "admin", "password": PASSWORD},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _next(hass, freezer, seconds=31) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_values(hass, router, entry) -> None:
    """All values of the pages arrive."""

    def value(entity):
        return hass.states.get(entity).state

    assert float(value(S + "fibre_signal_received")) == pytest.approx(-21.43, abs=0.01)
    assert float(value(S + "fibre_signal_sent")) == pytest.approx(1.82, abs=0.01)
    assert float(value(S + "fibre_temperature")) == 33.75
    assert float(value(S + "downloaded")) == 15
    assert float(value(S + "uploaded")) == 1
    assert value(S + "download_speed") == "unknown"
    assert value(S + "fibre_errors") == "3"
    assert value(S + "wi_fi_devices") == "2"
    assert value(S + "wi_fi_5_ghz") == "Home 5"
    state = hass.states.get(S + "wi_fi_2_4_ghz")
    assert (state.state, state.attributes["on"]) == ("Home & 24", False)
    assert value(S + "lan_1_speed") == "1000"
    assert value(S + "lan_2_speed") == "unknown"
    assert value(B + "internet") == value(B + "fibre") == value(B + "lan_1") == "on"
    assert value(B + "lan_2") == "off"
    assert er.async_get(hass).async_get(S + "public_ip_address").disabled_by
    [device] = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert device.identifiers == {(DOMAIN, router.serial)}
    assert (device.sw_version, device.hw_version) == ("V2.1.07-211126", "V4.1")


async def test_speed(hass, router, entry, freezer) -> None:
    """The speed comes from the counters, and a restart gives no false peak."""
    entry.runtime_data.data.router.read_at -= 30
    router.received += 37_500_000
    await _next(hass, freezer)
    speed = float(hass.states.get(S + "download_speed").state)
    assert 0.1 < speed <= 10.01
    router.received = 1000
    await _next(hass, freezer)
    assert hass.states.get(S + "download_speed").state == "unknown"


async def test_who_is_home(hass, router, entry, freezer) -> None:
    """Wi-Fi devices come, go after 3 minutes, and stay known after a restart."""
    name = "device_tracker.phone"
    state = hass.states.get(name)
    assert (state.state, state.attributes["signal_dbm"]) == ("home", -46)
    assert state.attributes["ip"] == "192.168.1.30"
    unique_id = er.async_get(hass).async_get(name).unique_id
    assert unique_id == f"{router.serial}_{mac(1)}"
    assert len(hass.states.async_all("device_tracker")) == 2
    router.clients = [(mac(2), -80), (mac(3), -60)]
    await _next(hass, freezer)
    assert hass.states.get("device_tracker.printer").state == "home"
    assert hass.states.get(name).state == "home"
    await _next(hass, freezer, 181)
    assert hass.states.get(name).state == "not_home"
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(name).state == "not_home"
    assert len(hass.states.async_all("device_tracker")) == 3


async def test_login_ends(hass, router, entry, freezer) -> None:
    """Home Assistant asks for the code once, and does not try by itself."""
    router.inside = False
    await _next(hass, freezer)
    assert hass.states.get(S + "fibre_signal_received").state == "unavailable"
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == ["reauth"]
    await _next(hass, freezer, 300)
    assert len(hass.config_entries.flow.async_progress()) == 1
    assert router.logins == []


async def test_router_away(hass, router, entry, freezer) -> None:
    """A router that is off comes back without a new login."""
    router.broken = True
    await _next(hass, freezer)
    assert hass.states.get(B + "internet").state == "unavailable"
    assert not hass.config_entries.flow.async_progress()
    router.broken = False
    await _next(hass, freezer)
    assert hass.states.get(B + "internet").state == "on"


async def test_view_only(hass, router, entry, freezer) -> None:
    """Nothing on the router is ever changed."""
    await _next(hass, freezer)
    assert {method for method, _ in router.paths} == {"GET"}
    assert {path.split("_")[0] for _, path in router.paths} == {"status"}


async def test_report_is_private(hass, router, entry) -> None:
    """The report has no names, addresses, serial number or password."""
    report = json.dumps(await async_get_config_entry_diagnostics(hass, entry))
    private = ("Home 5", "Phone", "192.168.", "203.0.", "02:00")
    for secret in (PASSWORD, router.serial, router.host, *private):
        assert secret not in report


async def test_remove(hass, entry) -> None:
    """The integration stops cleanly."""
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED
