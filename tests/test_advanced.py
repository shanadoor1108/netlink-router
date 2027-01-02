"""DNS, addresses, port forwards, blocking and the Wi-Fi login."""

from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.netlink_router.const import DOMAIN
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .conftest import PASSWORD, mac

SWITCH = "switch.netlink_router_"


@pytest.fixture(autouse=True)
def _no_waiting():
    """The simulated router needs no time."""
    with patch(
        "custom_components.netlink_router.advanced.asyncio.sleep",
        AsyncMock(return_value=None),
    ):
        yield


@pytest.fixture
async def entry(hass, router):
    """Add a router with changes allowed."""
    router.inside = True
    router.wifi_off = [0, 0]
    found = MockConfigEntry(
        domain=DOMAIN,
        unique_id=router.serial,
        data={"host": router.host, "username": "admin", "password": PASSWORD},
        options={"control": True},
    )
    found.add_to_hass(hass)
    assert await hass.config_entries.async_setup(found.entry_id)
    await hass.async_block_till_done()
    return found


async def _do(hass, action, **data):
    await hass.services.async_call(DOMAIN, action, data, blocking=True)
    await hass.async_block_till_done()


async def _refused(hass, router, action, **data) -> None:
    """Nothing may be sent when a value is wrong."""
    count = len(router.changes)
    with pytest.raises(HomeAssistantError):
        await _do(hass, action, **data)
    assert len(router.changes) == count


async def test_dns(hass, router, entry) -> None:
    """Two servers, one server, and back to the provider."""
    await _do(hass, "set_dns", servers=["1.1.1.1", "8.8.8.8"])
    assert router.dns == ["1", "1.1.1.1", "8.8.8.8"]
    await _do(hass, "set_dns", servers=["9.9.9.9"])
    assert router.dns == ["1", "9.9.9.9", "9.9.9.9"]
    await _do(hass, "set_dns")
    assert router.dns[0] == "0"
    for wrong in (["x"], ["127.0.0.1"], ["1.1.1.1", "2.2.2.2", "3.3.3.3"]):
        await _refused(hass, router, "set_dns", servers=wrong)


async def test_unknown_network_page(hass, router, entry) -> None:
    """A half-filled form could cut everybody off, so it is not sent."""
    router.dhcp_type = 2
    await _refused(hass, router, "set_dns", servers=["1.1.1.1"])


async def test_fixed_address(hass, router, entry) -> None:
    """A device gets a fixed address, and loses it again."""
    await _do(hass, "add_fixed_address", mac=mac(1).upper(), ip="192.168.1.60")
    assert router.fixed[-1] == {
        "macAddr_Dhcp": "02-00-00-00-03-01",
        "ipAddr_Dhcp": "192.168.1.60",
    }
    for device, ip in (
        (mac(1), "192.168.1.61"),
        (mac(2), "192.168.1.60"),
        (mac(2), "192.168.1.1"),
        (mac(2), "192.168.2.5"),
        (mac(2), "192.168.1.255"),
        ("nonsense", "192.168.1.62"),
    ):
        await _refused(hass, router, "add_fixed_address", mac=device, ip=ip)
    await _do(hass, "remove_fixed_address", mac=mac(1))
    assert len(router.fixed) == 1
    await _refused(hass, router, "remove_fixed_address", mac=mac(1))


async def test_port_forward(hass, router, entry) -> None:
    """A port is opened and closed."""
    data = {"port": 8080, "ip": "192.168.1.30", "to_port": 443}
    await _do(hass, "add_port_forward", name="My camera!", **data)
    assert router.forwards == [
        {
            "svrName": "My_camera",
            "wanStartPort": 8080,
            "wanEndPort": 8080,
            "protoType": 1,
            "lanPort": 443,
            "serverIp": "192.168.1.30",
            "enable": "1",
            "remotehost": "",
        }
    ]
    await _refused(hass, router, "add_port_forward", **data)
    for port, ip in (("0", "192.168.1.30"), ("81", "192.168.1.1"), ("x", "x")):
        await _refused(hass, router, "add_port_forward", port=port, ip=ip)
    await _do(
        hass, "add_port_forward", port="8000-8010", ip="192.168.1.31", protocol="udp"
    )
    await _do(hass, "remove_port_forward", port=8080)
    assert [x["wanStartPort"] for x in router.forwards] == [8000]
    await _refused(hass, router, "remove_port_forward", port=8000)


async def test_dynamic_dns(hass, router, entry) -> None:
    """A name is added with its login, switched, and removed."""
    data = {"service": "noip", "username": "me@example.com"}
    name = {"hostname": "home.example.net"}
    await _do(hass, "add_dynamic_dns", password="example_pass", **name, **data)
    sent = router.changes[-1][1]
    assert sent["noippassword"] == "example_pass"
    assert sent["dynpassword"] == ""
    await _refused(hass, router, "add_dynamic_dns", password="a", **name, **data)
    other = {"hostname": "b.example.net"}
    await _refused(hass, router, "add_dynamic_dns", password='a"b', **other, **data)
    await _switch(hass, "dynamic_dns", "off", "on")
    assert router.ddns_on
    await _do(hass, "remove_dynamic_dns", **name)
    assert router.ddns == []


async def _switch(hass, name, before, after) -> None:
    assert hass.states.get(SWITCH + name).state == before
    await hass.services.async_call(
        "switch", f"turn_{after}", {"entity_id": SWITCH + name}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH + name).state == after


async def test_block_address(hass, router, entry) -> None:
    """An address is blocked, and the blocking is turned on."""
    await _do(hass, "block_address", ip="192.168.1.32")
    assert router.ip_block
    assert hass.states.get(SWITCH + "block_by_address").state == "on"
    await _do(hass, "block_address", ip="192.168.1.32", protocol="udp", port=53)
    assert [x["filterName"] for x in router.ips] == ["mn_1.32", "mn_1.32_u53"]
    await _refused(hass, router, "block_address", ip="192.168.1.1")
    await _refused(hass, router, "block_address", ip="192.168.1.33", port="80")
    await _refused(hass, router, "block_address", ip="192.168.1.33", protocol="tcp")
    await _switch(hass, "block_by_address", "on", "off")
    await _do(hass, "unblock_address", ip="192.168.1.32")
    assert router.ips == []


async def test_white_list_is_left_alone(hass, router, entry) -> None:
    """A white list opens only what is on it."""
    router.ip_white = router.site_white = True
    await _refused(hass, router, "block_address", ip="192.168.1.32")
    await _refused(hass, router, "block_website", website="example.com")
    router.site_white, router.turns_white = False, True
    with pytest.raises(HomeAssistantError, match="Whitelist"):
        await _do(hass, "block_website", website="example.com")
    assert not router.site_block


async def test_block_website(hass, router, entry) -> None:
    """The right website is opened again."""
    await _do(hass, "block_website", website="https://www.Example.com/page")
    await _do(hass, "block_website", website="second.example.org")
    assert router.site_block
    await _do(hass, "unblock_website", website="example.com")
    assert router.sites == [{"url": "second.example.org"}]
    for wrong in ("not a site", "com", ""):
        await _refused(hass, router, "block_website", website=wrong)
    await _switch(hass, "block_websites", "on", "off")


async def test_daily_restart(hass, router, entry) -> None:
    """The time stays when it is turned off and on."""
    await _switch(hass, "restart_every_day", "on", "off")
    assert router.plan == [0, 1, 1]
    await _switch(hass, "restart_every_day", "off", "on")
    assert router.plan == [254, 1, 1]


async def test_wifi_login(hass, router, entry) -> None:
    """Only the chosen Wi-Fi changes."""
    key = "new 'key\\ 123"
    await _do(hass, "set_wifi", band="2.4 GHz", name="New & name", password=key)
    assert router.keys == ["first-example-key", key]
    assert router.names == ["Home 5", "New &amp; name"]
    await _refused(hass, router, "set_wifi", band="5 GHz", password="short")
    router.wifi_off[0] = 1
    await _refused(hass, router, "set_wifi", band="5 GHz", password="long-enough")


async def test_home_assistant_stays_online(hass, router, entry) -> None:
    """Its own address and Wi-Fi are left alone."""
    adapters = [{"ipv4": [{"address": "192.168.1.30"}]}]
    with patch(
        "homeassistant.components.network.async_get_adapters",
        AsyncMock(return_value=adapters),
    ):
        await _refused(hass, router, "block_address", ip="192.168.1.30")
        await _refused(hass, router, "set_wifi", band="5 GHz", password="long-enough")
        await _do(hass, "block_address", ip="192.168.1.31")


async def test_get_settings(hass, router, entry) -> None:
    """The lists come back without a password."""
    await _do(hass, "add_port_forward", port="8000-8010", ip="192.168.1.31")
    await _do(hass, "block_website", website="example.com")
    await _do(hass, "block_address", ip="192.168.1.32")
    found = await hass.services.async_call(
        DOMAIN, "get_settings", {}, blocking=True, return_response=True
    )
    assert found == {
        "network": "192.168.1.0/24",
        "dns_servers": [],
        "fixed_addresses": [{"mac": "02:00:00:00:0b:0b", "ip": "192.168.1.50"}],
        "port_forwards": [
            {
                "name": "Port_8000",
                "port": "8000-8010",
                "protocol": "tcp",
                "ip": "192.168.1.31",
                "to_port": 8000,
                "on": True,
            }
        ],
        "dynamic_dns": [],
        "blocked_addresses": [{"name": "mn_1.32", "ip": "192.168.1.32", "port": None}],
        "blocked_websites": ["example.com"],
    }


async def test_only_when_allowed(hass, router, entry) -> None:
    """Without permission no action works, not even reading the lists."""
    hass.config_entries.async_update_entry(entry, options={"control": False})
    assert await hass.config_entries.async_reload(entry.entry_id)
    with pytest.raises(ServiceValidationError):
        await _do(hass, "set_dns", servers=["1.1.1.1"])
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "get_settings", {}, blocking=True, return_response=True
        )
    assert router.changes == []


async def test_model_without_the_page(hass, router, entry) -> None:
    """A missing page is not mistaken for an ended login."""
    router.no_settings = True
    with pytest.raises(HomeAssistantError, match="does not have this setting"):
        await _do(hass, "block_website", website="example.com")


async def test_change_not_taken_over(hass, router, entry) -> None:
    """A change that the router ignores is reported."""
    router.deaf = True
    with pytest.raises(HomeAssistantError, match="does not show the change"):
        await _do(hass, "set_dns", servers=["1.1.1.1"])
