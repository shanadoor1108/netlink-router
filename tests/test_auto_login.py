"""Logging in again without a person. Off until somebody allows it."""

from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.netlink_router.const import DOMAIN
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType

from .conftest import PASSWORD

FIBRE = "binary_sensor.netlink_router_fibre"


@pytest.fixture
async def entry(hass, router):
    """Add a router that is logged out, with automatic login."""
    found = MockConfigEntry(
        domain=DOMAIN,
        unique_id=router.serial,
        data={"host": router.host, "username": "admin", "password": PASSWORD},
        options={"auto_login": True, "control": True},
    )
    found.add_to_hass(hass)
    await hass.config_entries.async_setup(found.entry_id)
    await hass.async_block_till_done()
    return found


async def _later(hass, freezer, seconds=6) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


def _asked(hass) -> bool:
    return bool(hass.config_entries.flow.async_progress())


async def test_logs_in_at_start(hass, router, entry) -> None:
    """One login, and nobody is asked."""
    assert entry.state is ConfigEntryState.LOADED
    assert len(router.logins) == 1
    assert not _asked(hass)


async def test_logs_in_again(hass, router, entry, freezer) -> None:
    """The router ended the login, and the sensors stay."""
    await _later(hass, freezer, 90)
    router.inside = False
    await _later(hass, freezer)
    assert len(router.logins) == 2
    assert hass.states.get(FIBRE).state == "on"
    assert not _asked(hass)


async def test_waits_when_pushed_out(hass, router, entry, freezer) -> None:
    """Somebody else uses the router's page: no fight over the login."""
    router.inside = False
    await _later(hass, freezer)
    await _later(hass, freezer)
    assert len(router.logins) == 1
    assert hass.states.get(FIBRE).state == "unavailable"
    await _later(hass, freezer, 60)
    assert len(router.logins) == 2
    assert hass.states.get(FIBRE).state == "on"
    assert not _asked(hass)


async def test_stops_after_two_tries(hass, router, entry, freezer) -> None:
    """A changed password must not lock the router."""
    await _later(hass, freezer, 90)
    router.inside, router.password = False, "changed"
    for _ in range(5):
        await _later(hass, freezer, 90)
    assert len(router.logins) == 3
    assert _asked(hass)
    codes = [x["verification_code"] for x in router.logins]
    assert len(set(codes)) == 3


async def test_change_logs_in_first(hass, router, entry, freezer) -> None:
    """An action works although the login just ended."""
    freezer.tick(timedelta(seconds=90))
    router.inside = False
    with patch(
        "custom_components.netlink_router.advanced.asyncio.sleep",
        AsyncMock(return_value=None),
    ):
        await hass.services.async_call(
            DOMAIN, "set_dns", {"servers": ["1.1.1.1"]}, blocking=True
        )
    assert router.dns == ["1", "1.1.1.1", "1.1.1.1"]


async def test_router_off_is_no_refusal(hass, router, entry, freezer) -> None:
    """After a restart of the router it comes back by itself."""
    router.broken = True
    await _later(hass, freezer, 90)
    assert hass.states.get(FIBRE).state == "unavailable"
    router.broken = router.inside = False
    await _later(hass, freezer, 90)
    assert hass.states.get(FIBRE).state == "on"
    assert not _asked(hass)


def _user(router, **more):
    return {"host": router.host, "username": "admin", "password": PASSWORD, **more}


async def test_add_without_code(hass, router) -> None:
    """With the box ticked, no code is asked."""
    flow = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    wrong = _user(router, auto_login=True) | {"password": "nope"}
    result = await flow.async_configure(result["flow_id"], wrong)
    assert result["errors"] == {"base": "login_refused"}
    assert len(router.logins) == 2
    result = await flow.async_configure(
        result["flow_id"], _user(router, auto_login=True)
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == _user(router)
    assert result["options"] == {"auto_login": True}


async def test_allow_it_when_asked(hass, router) -> None:
    """The box is also in the message that asks for the code."""
    found = MockConfigEntry(
        domain=DOMAIN,
        unique_id=router.serial,
        data=_user(router),
        options={"control": True},
    )
    found.add_to_hass(hass)
    await hass.config_entries.async_setup(found.entry_id)
    await hass.async_block_till_done()
    assert router.logins == []
    (flow,) = hass.config_entries.flow.async_progress()
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"username": "admin", "auto_login": True}
    )
    assert result["reason"] == "reauth_successful"
    assert found.options == {"control": True, "auto_login": True}
    assert found.data == _user(router)
