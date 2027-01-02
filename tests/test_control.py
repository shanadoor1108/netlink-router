"""Changing settings. Off until a person allows it."""

from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.netlink_router.const import DOMAIN
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from .conftest import PASSWORD, mac

SWITCH = "switch.netlink_router_"
RESTART = "button.netlink_router_restart"


@pytest.fixture(autouse=True)
def _no_waiting():
    """The simulated router needs no time."""
    with patch(
        "custom_components.netlink_router.api.asyncio.sleep",
        AsyncMock(return_value=None),
    ):
        yield


async def _add(hass, router, **options):
    router.inside = True
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=router.serial,
        data={"host": router.host, "username": "admin", "password": PASSWORD},
        options=options,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.fixture
async def entry(hass, router):
    """Add a router with changes allowed."""
    return await _add(hass, router, control=True)


async def _turn(hass, entity, on) -> None:
    await hass.services.async_call(
        "switch",
        "turn_on" if on else "turn_off",
        {"entity_id": entity},
        blocking=True,
    )
    await hass.async_block_till_done()


async def test_off_at_first(hass, router) -> None:
    """Without permission there is nothing to press, and only status pages are read."""
    entry = await _add(hass, router)
    assert not hass.states.async_all(["switch", "button"])
    assert all(path.startswith("status_") for _, path in router.paths)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        result["flow_id"], {"control": True}
    )
    await hass.async_block_till_done()
    assert hass.states.get(RESTART)
    assert len(hass.states.async_all("switch")) == 9
    result = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        result["flow_id"], {"control": False}
    )
    await hass.async_block_till_done()
    assert not hass.states.async_all(["switch", "button"])
    assert router.changes == []


async def test_protection(hass, router, entry) -> None:
    """Each switch sends the form of its own page."""
    for name, start, form, fields in (
        ("upnp", "on", "formUpnp", {"daemon": "0", "save": "Save"}),
        ("attack_protection", "off", "formDos", {"dosEnble": "on"}),
        ("firewall_on_high", "off", "formFirewall", {"filterLevel": "2"}),
    ):
        entity = SWITCH + name
        assert hass.states.get(entity).state == start
        await _turn(hass, entity, start == "off")
        assert hass.states.get(entity).state != start
        sent = router.changes[-1]
        assert sent[0] == form
        assert fields.items() <= sent[1].items()
        assert sent[1]["csrftoken"] == "tok"
    await _turn(hass, SWITCH + "upnp", True)
    assert router.changes[-1][1]["ext_if"] == "65535"


async def test_wifi(hass, router, entry) -> None:
    """Wi-Fi goes off and on again with the same settings."""
    entity = SWITCH + "wi_fi_2_4_ghz"
    assert hass.states.get(entity).state == "off"
    await _turn(hass, entity, True)
    assert hass.states.get(entity).state == "on"
    assert router.changes[-1] == (
        "formWlanSetup",
        {
            "band": "10",
            "mode": "0",
            "ssid": "Home & 24",
            "wl_wmm_func": "ON",
            "chanwid": "0",
            "ctlband": "1",
            "chan": "6",
            "txpower": "1",
            "wl_limitstanum": "0",
            "wl_stanum": "",
            "regdomain_demo": "14",
            "submit-url": "/admin/wlbasic.asp",
            "save": "Apply Changes",
            "basicrates": "15",
            "operrates": "4095",
            "wlan_idx": "1",
            "Band2G5GSupport": "1",
            "wlanBand2G5GSelect": "",
            "dfs_enable": "1",
            "csrftoken": "tok",
        },
    )
    await _turn(hass, entity, False)
    assert hass.states.get(entity).state == "off"
    assert router.changes[-1][1]["wlanDisabled"] == "ON"
    assert "ssid" not in router.changes[-1][1]


async def test_own_wifi_stays(hass, router, entry) -> None:
    """Home Assistant never cuts itself off."""
    adapters = [{"ipv4": [{"address": "192.168.1.30"}]}]
    count = len(router.changes)
    with (
        patch(
            "homeassistant.components.network.async_get_adapters",
            AsyncMock(return_value=adapters),
        ),
        pytest.raises(ServiceValidationError),
    ):
        await _turn(hass, SWITCH + "wi_fi_5_ghz", False)
    assert len(router.changes) == count


async def test_block(hass, router, entry) -> None:
    """A device is blocked only through a black list that is already on."""
    registry = er.async_get(hass)
    entity = registry.async_get_entity_id(
        "switch", DOMAIN, f"{router.serial}_block_{mac(1)}"
    )
    assert registry.async_get(entity).disabled_by
    registry.async_update_entity(entity, disabled_by=None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(entity).state == "unavailable"
    assert hass.states.get(entity).name == "Netlink router Block Phone"
    with pytest.raises(HomeAssistantError):
        await entry.runtime_data.async_change(
            entry.runtime_data.client.set_blocked(mac(1), True)
        )
    assert router.changes == []
    router.filter_on = True
    entry.runtime_data._settings_at = entry.runtime_data._full_at = 0
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(entity).state == "off"
    await _turn(hass, entity, True)
    assert hass.states.get(entity).state == "on"
    assert router.blocked == ["02-00-00-00-0a-0a", mac(1).replace(":", "-")]
    router.clients = [(mac(2), -80)]
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await _turn(hass, entity, False)
    assert router.blocked == ["02-00-00-00-0a-0a"]
    assert router.changes[-1][1]["bcdata"] == "ld4:name1:13:mac17:02-00-00-00-03-01ee"


async def test_restart(hass, router, entry) -> None:
    """After a restart Home Assistant asks for the new code."""
    await hass.services.async_call(
        "button", "press", {"entity_id": RESTART}, blocking=True
    )
    await hass.async_block_till_done()
    assert [x[0] for x in router.changes] == ["formReboot"]
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == ["reauth"]


async def test_not_accepted(hass, router, entry) -> None:
    """A change that did not work is not shown as done."""
    router.deaf = True
    with pytest.raises(HomeAssistantError):
        await _turn(hass, SWITCH + "wi_fi_2_4_ghz", True)
    assert hass.states.get(SWITCH + "wi_fi_2_4_ghz").state == "off"
    await _turn(hass, SWITCH + "upnp", False)
    assert hass.states.get(SWITCH + "upnp").state == "on"


async def test_cable(hass, router, freezer) -> None:
    """A cable is noticed after 5 seconds, with one small page."""
    await _add(hass, router)
    router.paths.clear()
    router.lan_1 = "down"
    freezer.tick(timedelta(seconds=6))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get("binary_sensor.netlink_router_lan_1").state == "off"
    assert router.paths == [("GET", "status_ethernet_info.asp")]
    assert hass.states.get("device_tracker.phone").state == "home"


async def test_older_model(hass, router) -> None:
    """Pages that a model does not have give no switches."""
    router.no_settings = True
    await _add(hass, router, control=True)
    assert {s.entity_id for s in hass.states.async_all("switch")} == {
        SWITCH + "wi_fi_2_4_ghz",
        SWITCH + "wi_fi_5_ghz",
    }
