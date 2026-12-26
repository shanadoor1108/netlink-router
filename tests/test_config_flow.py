"""Adding the router, and logging in again."""

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.netlink_router.api import home_address
from custom_components.netlink_router.const import DOMAIN
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType

from .conftest import PASSWORD


def _user(router, **changes):
    return {
        "host": router.host,
        "username": "admin",
        "password": PASSWORD,
        **changes,
    }


async def _start(hass, router, **changes):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["step_id"] == "user"
    assert not result["errors"]
    return await _send(hass, result, _user(router, **changes))


async def _send(hass, result, data):
    return await hass.config_entries.flow.async_configure(result["flow_id"], data)


async def test_typed_code_adds_router(hass, router) -> None:
    """The code is shown, and only what the person types is sent."""
    result = await _start(hass, router)
    assert result["step_id"] == "code"
    assert result["description_placeholders"]["code"] == router.code
    assert router.logins == []
    result = await _send(hass, result, {"code": f" {router.code} "})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == router.serial
    assert result["data"] == _user(router)
    await hass.async_block_till_done()
    assert result["result"].state is ConfigEntryState.LOADED


async def test_wrong_code_then_right(hass, router) -> None:
    """A wrong code is never corrected by itself."""
    result = await _start(hass, router)
    result = await _send(hass, result, {"code": "wrong"})
    assert (result["step_id"], result["errors"]) == ("user", {"base": "login_refused"})
    assert [x["verification_code"] for x in router.logins] == ["wrong"]
    suggested = {
        k.schema: (k.description or {}).get("suggested_value")
        for k in result["data_schema"].schema
    }
    assert suggested["password"] is None
    result = await _send(hass, result, _user(router))
    result = await _send(hass, result, {"code": router.code})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_wrong_password(hass, router) -> None:
    """A wrong password is refused."""
    result = await _start(hass, router, password="nope")
    result = await _send(hass, result, {"code": router.code})
    assert result["errors"] == {"base": "login_refused"}


async def test_old_code(hass, router, monkeypatch) -> None:
    """An old code is not sent."""
    monkeypatch.setattr("custom_components.netlink_router.api.FORM_LIFETIME", -1)
    result = await _start(hass, router)
    result = await _send(hass, result, {"code": router.code})
    assert (result["step_id"], result["errors"]) == ("code", {"base": "code_too_old"})
    assert result["description_placeholders"]["code"] == router.code
    assert router.logins == []


async def test_other_device(hass, router) -> None:
    """The password never goes to something that is not a Netlink."""
    router.other_page = True
    result = await _start(hass, router)
    assert result["errors"] == {"base": "not_netlink"}
    assert all(method == "GET" for method, _ in router.paths)


async def test_no_answer(hass, router) -> None:
    """A dead address gives a clear message."""
    result = await _start(hass, router, host="127.0.0.1:1")
    assert result["errors"] == {"base": "cannot_connect"}


@pytest.mark.parametrize("host", ["8.8.8.8", "example.com", "192.168.1.1:99999", "x"])
async def test_only_home_addresses(hass, router, host) -> None:
    """The password can't leave the home."""
    result = await _start(hass, router, host=host)
    assert result["errors"] == {"host": "invalid_host"}
    assert router.paths == []


def test_home_address() -> None:
    """Addresses are cleaned up."""
    assert home_address(" http://192.168.1.1/ ") == "192.168.1.1"
    assert home_address("10.0.0.1:8080") == "10.0.0.1:8080"
    assert home_address("0.0.0.0") is None


async def test_same_router_twice(hass, router) -> None:
    """The same address is refused before the password is used."""
    MockConfigEntry(domain=DOMAIN, unique_id="x", data=_user(router)).add_to_hass(hass)
    result = await _start(hass, router)
    assert result["reason"] == "already_configured"
    assert router.logins == []


@pytest.fixture
async def ended(hass, router):
    """Return the login form that opens after the router ended the login."""
    entry = MockConfigEntry(domain=DOMAIN, unique_id=router.serial, data=_user(router))
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [f["step_id"] for f in flows] == ["reauth_confirm"]
    result = await hass.config_entries.flow.async_configure(flows[0]["flow_id"])
    assert result["description_placeholders"]["code"] == router.code
    assert router.logins == []
    return entry, result


async def test_new_code_only(hass, router, ended) -> None:
    """The saved password is used, and only the code is typed."""
    entry, result = ended
    result = await _send(hass, result, {"username": "admin", "code": router.code})
    assert result["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data == _user(router)


async def test_new_login_without_code(hass, router, ended) -> None:
    """Without a code nothing is sent."""
    _, result = ended
    result = await _send(hass, result, {"username": "admin"})
    assert result["errors"]["base"] in ("login_refused", "type_code")
    assert router.logins == []


async def test_new_login_other_router(hass, router, ended) -> None:
    """Another router at the same address is not mixed up."""
    _, result = ended
    router.serial = "OTHER"
    result = await _send(hass, result, {"username": "admin", "code": router.code})
    assert result["reason"] == "wrong_device"


async def test_new_login_after_no_answer(hass, router, ended) -> None:
    """When the router was off, the next try shows a code first."""
    _, result = ended
    router.broken = True
    result = await _send(hass, result, {"username": "admin", "code": router.code})
    assert result["errors"]["base"] in ("not_netlink", "cannot_connect")
    router.broken = False
    result = await _send(hass, result, {"username": "admin"})
    assert result["errors"] == {"base": "type_code"}
    assert result["description_placeholders"]["code"] == router.code
    result = await _send(hass, result, {"username": "admin", "code": router.code})
    assert result["reason"] == "reauth_successful"
