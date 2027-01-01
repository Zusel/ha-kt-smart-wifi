"""Tests inside Home Assistant."""

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed
import voluptuous as vol

from custom_components.kt_smart_wifi import client, config_flow, coordinator, esptouch, push
from custom_components.kt_smart_wifi.const import DOMAIN

from .conftest import DEVICE_KEY, MAC, CloudConnection, FakePlug

ENTITY = "switch.testdose"


async def start_flow(hass: HomeAssistant, data: dict | None = None):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert flow["type"] == "menu"
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"next_step_id": "search"}
    )
    assert flow["type"] == "form"
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], data or {})
    await hass.async_block_till_done()
    return result


async def poll(hass: HomeAssistant, seconds: int = 11) -> None:
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_setup_switch_unload(hass: HomeAssistant, integration_plug: FakePlug) -> None:
    result = await start_flow(hass)
    assert result["type"] == "create_entry"
    assert result["title"] == "Testdose"
    assert hass.states.get(ENTITY).state == "off"

    for service, state in (("turn_on", "on"), ("turn_off", "off")):
        await hass.services.async_call("switch", service, {"entity_id": ENTITY}, blocking=True)
        assert hass.states.get(ENTITY).state == state
        assert integration_plug.on is (state == "on")

    integration_plug.on = True  # button on the plug
    await poll(hass)
    assert hass.states.get(ENTITY).state == "on"

    entry = result["result"]
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_switch_error_keeps_state(hass: HomeAssistant, integration_plug: FakePlug) -> None:
    await start_flow(hass)
    integration_plug.result = 1
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("switch", "turn_on", {"entity_id": ENTITY}, blocking=True)
    assert hass.states.get(ENTITY).state == "off"


async def test_address_change(hass: HomeAssistant, integration_plug: FakePlug) -> None:
    result = await start_flow(hass)
    kt = result["result"].runtime_data.client
    kt.device = client.replace(kt.device, host="127.0.0.1", key="0123456789abcdef")
    await poll(hass)
    assert hass.states.get(ENTITY).state == "off"
    assert kt.device.key == DEVICE_KEY


async def test_offline_and_back(hass: HomeAssistant, integration_plug: FakePlug) -> None:
    await start_flow(hass)
    with patch.object(client.KTClient, "async_get_state", side_effect=client.KTError("x")):
        await poll(hass)
        assert hass.states.get(ENTITY).state == "unavailable"
    await poll(hass, 30)
    assert hass.states.get(ENTITY).state == "off"


async def test_flow_errors(hass: HomeAssistant, integration_plug: FakePlug) -> None:
    with patch.object(config_flow, "async_search", AsyncMock(side_effect=client.KTError("x"))):
        assert (await start_flow(hass))["errors"] == {"base": "search_failed"}
    with patch.object(config_flow, "async_search", AsyncMock(return_value=[])):
        result = await start_flow(hass)
    assert result["errors"] == {"base": "no_devices_found"}
    # The same flow can be completed after an error.
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": "127.0.0.1"}
    )
    assert result["type"] == "create_entry"
    assert (await start_flow(hass))["reason"] == "already_configured"


async def test_flow_unsupported(hass: HomeAssistant, integration_plug: FakePlug) -> None:
    integration_plug.device_type = 18
    assert (await start_flow(hass))["reason"] == "unsupported_device"


async def test_broadcast_targets(hass: HomeAssistant) -> None:
    assert await coordinator.async_broadcast_targets(hass)


async def start_pairing(hass: HomeAssistant, **data: str):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"next_step_id": "pair"})
    data = {"ssid": "TestNetz", "password": "geheim-123"} | data
    return await hass.config_entries.flow.async_configure(flow["flow_id"], data)


async def finish_pairing(hass: HomeAssistant, result):
    assert result["type"] == "progress"
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    await hass.async_block_till_done()
    return result


async def test_pairing(hass: HomeAssistant, integration_plug: FakePlug) -> None:
    pair = AsyncMock(return_value=esptouch.PairingResult(MAC, "127.0.0.1"))
    with patch.object(config_flow, "async_pair", pair):
        result = await finish_pairing(hass, await start_pairing(hass, bssid="0a:1b:2c:3d:4e:5f"))
    assert result["type"] == "create_entry"
    assert pair.await_args.args[:2] == ("TestNetz", "geheim-123")
    assert pair.await_args.kwargs == {"bssid": bytes.fromhex("0A1B2C3D4E5F")}
    assert "geheim-123" not in str(result["data"])
    assert hass.states.get(ENTITY).state == "off"


async def test_pairing_errors(hass: HomeAssistant, integration_plug: FakePlug) -> None:
    result = await start_pairing(hass, password="kurz", bssid="xx", ssid="ä" * 17)
    assert result["errors"] == {
        "ssid": "invalid_ssid",
        "password": "invalid_password",
        "bssid": "invalid_bssid",
    }
    for error, key in (
        (esptouch.PairingTimeout("x"), "pairing_timeout"),
        (client.KTError("x"), "pairing_failed"),
    ):
        with patch.object(config_flow, "async_pair", AsyncMock(side_effect=error)):
            result = await finish_pairing(hass, await start_pairing(hass))
        assert result["step_id"] == "pair"
        assert result["errors"] == {"base": key}


async def test_closing_dialog_stops_pairing(
    hass: HomeAssistant, integration_plug: FakePlug
) -> None:
    stopped = asyncio.Event()

    async def pair(*args, **kwargs):
        try:
            await asyncio.sleep(60)
        finally:
            stopped.set()

    with patch.object(config_flow, "async_pair", pair):
        result = await start_pairing(hass)
        await asyncio.sleep(0.05)
        hass.config_entries.flow.async_abort(result["flow_id"])
        async with asyncio.timeout(2):
            await stopped.wait()


async def test_firmware_and_timers(hass: HomeAssistant, integration_plug: FakePlug) -> None:
    entry = (await start_flow(hass))["result"]
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert device.sw_version == "1.1.6"
    sensor = "sensor.testdose_active_timers_in_the_plug"
    assert hass.states.get(sensor).state == "1"  # the second timer is disabled

    integration_plug.fail = {1294}
    entry.runtime_data._next_timer_read = 0
    await poll(hass)
    assert hass.states.get(sensor).state == "unavailable"
    assert hass.states.get(ENTITY).state == "off"


async def turn_on_for(hass: HomeAssistant, duration) -> None:
    await hass.services.async_call(
        DOMAIN, "turn_on_for", {"entity_id": ENTITY, "duration": duration}, blocking=True
    )


async def test_turn_on_for(hass: HomeAssistant, integration_plug: FakePlug) -> None:
    await start_flow(hass)
    await turn_on_for(hass, {"minutes": 30})
    assert integration_plug.on
    assert hass.states.get(ENTITY).state == "on"
    assert integration_plug.countdown == bytes.fromhex("0107080000000000")

    await turn_on_for(hass, "00:01:00")  # replaces the first one
    assert integration_plug.countdown == bytes.fromhex("01003c0000000000")

    # A normal "turn on" means on until further notice.
    await hass.services.async_call("switch", "turn_on", {"entity_id": ENTITY}, blocking=True)
    assert integration_plug.countdown == bytes(8)
    assert integration_plug.on


async def test_turn_on_for_errors(hass: HomeAssistant, integration_plug: FakePlug) -> None:
    await start_flow(hass)
    for duration in ({"seconds": 0}, {"hours": 19}):
        with pytest.raises(vol.Invalid):
            await turn_on_for(hass, duration)
    integration_plug.fail = {1299}
    with pytest.raises(HomeAssistantError):
        await turn_on_for(hass, {"minutes": 1})
    assert not integration_plug.on


async def test_action_without_plug(hass: HomeAssistant) -> None:
    """The action exists even if no plug is set up."""
    assert await async_setup_component(hass, DOMAIN, {})
    assert hass.services.has_service(DOMAIN, "turn_on_for")


@pytest.fixture
def local_push():
    """Use a free port and the local address."""
    with (
        patch.object(client, "RESTART_POLL", 0.01),
        patch.object(push, "SERVER_PORT", 0),
        patch.object(
            coordinator.network, "async_get_source_ip", AsyncMock(return_value="127.0.0.1")
        ),
    ):
        yield


async def set_push(hass: HomeAssistant, entry, enabled: bool) -> None:
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(flow["flow_id"], {"push": enabled})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


async def test_push(hass: HomeAssistant, integration_plug: FakePlug, local_push: None) -> None:
    entry = (await start_flow(hass))["result"]
    assert 1042 not in integration_plug.commands  # off by default

    await set_push(hass, entry, True)
    host, port = integration_plug.server
    assert host == "127.0.0.1"
    connected = "binary_sensor.testdose_connection_for_instant_updates"
    assert hass.states.get(connected).state == "off"
    cloud = await CloudConnection().open(port)
    assert await cloud.request(1) == bytes([127, 0, 0, 1]) + port.to_bytes(2, "big")
    assert (await cloud.request(2))[0] == 16
    assert (await cloud.request(3))[:2] == bytes([0, 30])
    assert await cloud.request(4, b"\x01\x01\x06\x00") == b""
    assert hass.states.get(connected).state == "on"
    for on in (True, False):
        integration_plug.on = on
        assert await cloud.request(8, bytes([on])) == b""
        await asyncio.sleep(0.05)
        assert hass.states.get(ENTITY).state == ("on" if on else "off")  # without a poll

    stranger = await CloudConnection().open(port)
    with pytest.raises(asyncio.IncompleteReadError):
        await stranger.request(8, b"\x01", mac="010203040506")
    # Another device that knows the MAC address of the plug.
    fake = await CloudConnection().open(port, "127.0.0.3")
    with pytest.raises((asyncio.IncompleteReadError, ConnectionResetError)):
        await fake.request(8, b"\x01")
    assert hass.states.get(ENTITY).state == "off"

    cloud.writer.close()
    await asyncio.sleep(0.05)
    assert hass.states.get(connected).state == "off"

    # An address change of Home Assistant is corrected, but not too often.
    integration_plug.server = ("10.0.0.1", port)
    entry.runtime_data._next_timer_read = 0
    await poll(hass)
    assert integration_plug.server[0] == "10.0.0.1"
    entry.runtime_data._next_timer_read = entry.runtime_data._next_server_change = 0
    await poll(hass)
    assert integration_plug.server == ("127.0.0.1", port)

    await set_push(hass, entry, False)
    assert integration_plug.server == ("iot.kangtai.com.cn", 27531)
    with pytest.raises(OSError):
        await CloudConnection().open(port)


@pytest.mark.parametrize("remove", [False, True])
async def test_push_restores_original_server(
    hass: HomeAssistant, integration_plug: FakePlug, local_push: None, remove: bool
) -> None:
    """The plug gets back what it had, not the server of the vendor."""
    integration_plug.server = ("10.1.2.3", 1234)
    entry = (await start_flow(hass))["result"]
    await set_push(hass, entry, True)
    assert integration_plug.server[0] == "127.0.0.1"
    # A new address of Home Assistant must not replace the stored original.
    with patch.object(
        coordinator.network, "async_get_source_ip", AsyncMock(return_value="127.0.0.9")
    ):
        entry.runtime_data._next_timer_read = entry.runtime_data._next_server_change = 0
        await poll(hass)
    assert integration_plug.server[0] == "127.0.0.9"
    if remove:
        await hass.config_entries.async_remove(entry.entry_id)
    else:
        await set_push(hass, entry, False)
        assert "original_server" not in entry.data
    assert integration_plug.server == ("10.1.2.3", 1234)


@pytest.mark.parametrize("remove", [False, True])
@pytest.mark.parametrize("own", [False, True])
async def test_push_without_original_server(
    hass: HomeAssistant, integration_plug: FakePlug, local_push: None, remove: bool, own: bool
) -> None:
    """Nothing is written if the original is unknown: already ours, or changed by 0.3.0."""
    entry = (await start_flow(hass))["result"]
    with patch.object(push, "SERVER_PORT", 0 if not own else (port := await free_port())):
        if own:
            integration_plug.server = ("127.0.0.1", port)
        else:
            integration_plug.server = ("127.0.0.8", 27531)  # old address of Home Assistant
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, "server_changed": True}
            )
        await set_push(hass, entry, True)
    assert "original_server" not in entry.data
    before = integration_plug.server
    assert before[0] == "127.0.0.1"
    writes = integration_plug.commands.count(1042)
    assert writes == (0 if own else 1)
    if remove:
        await hass.config_entries.async_remove(entry.entry_id)
    else:
        await set_push(hass, entry, False)
    assert integration_plug.server == before
    assert integration_plug.commands.count(1042) == writes


async def free_port() -> int:
    server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    server.close()
    return port


async def test_push_removed(
    hass: HomeAssistant, integration_plug: FakePlug, local_push: None
) -> None:
    entry = (await start_flow(hass))["result"]
    await set_push(hass, entry, True)
    assert integration_plug.server[0] == "127.0.0.1"
    with patch("custom_components.kt_smart_wifi.create_client", coordinator.create_client):
        await hass.config_entries.async_remove(entry.entry_id)
    assert integration_plug.server == ("iot.kangtai.com.cn", 27531)


async def test_push_port_taken(
    hass: HomeAssistant, integration_plug: FakePlug, local_push: None
) -> None:
    entry = (await start_flow(hass))["result"]
    with patch.object(push.asyncio, "start_server", AsyncMock(side_effect=OSError("in use"))):
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(flow["flow_id"], {"push": True})
        assert result["errors"] == {"base": "port_in_use"}
        # Taken only after the dialog.
        with patch.object(config_flow, "async_port_free", AsyncMock(return_value=True)):
            await set_push(hass, entry, True)
    assert integration_plug.server == ("iot.kangtai.com.cn", 27531)  # not redirected
    assert hass.states.get(ENTITY).state == "off"


async def test_push_keeps_plug_on(
    hass: HomeAssistant, integration_plug: FakePlug, local_push: None
) -> None:
    """Changing the server restarts the plug, which switches it off."""
    entry = (await start_flow(hass))["result"]
    await turn_on_for(hass, {"minutes": 5})
    await set_push(hass, entry, True)
    assert integration_plug.on  # postponed because of the countdown
    assert 1042 not in integration_plug.commands

    integration_plug.countdown = bytes(8)
    entry.runtime_data._next_timer_read = 0
    await poll(hass)
    assert 1042 in integration_plug.commands
    await asyncio.sleep(0.2)
    assert integration_plug.on


async def test_push_unreachable(
    hass: HomeAssistant, integration_plug: FakePlug, local_push: None
) -> None:
    """A container that does not publish the port is reported."""
    entry = (await start_flow(hass))["result"]
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    data = {"push": True, "push_address": "nonsense"}
    result = await hass.config_entries.options.async_configure(flow["flow_id"], data)
    assert result["errors"] == {"push_address": "invalid_address"}
    data["push_address"] = "127.0.0.2"  # address of the Docker host
    await hass.config_entries.options.async_configure(flow["flow_id"], data)
    await hass.async_block_till_done()
    host, port = integration_plug.server
    assert host == "127.0.0.2"

    kt = entry.runtime_data
    issues = ir.async_get(hass)
    await poll(hass)
    assert not issues.async_get_issue(DOMAIN, kt.push_issue_id)  # still has time
    kt._push_deadline = 0
    await poll(hass)
    assert issues.async_get_issue(DOMAIN, kt.push_issue_id)

    cloud = await CloudConnection().open(port)
    assert (await cloud.request(1))[:4] == bytes([127, 0, 0, 2])
    await cloud.request(2)
    assert not issues.async_get_issue(DOMAIN, kt.push_issue_id)
    cloud.writer.close()


async def test_push_rewritten_address(
    hass: HomeAssistant, integration_plug: FakePlug, local_push: None
) -> None:
    """Behind Docker's address translation, a report only makes us ask the plug."""
    entry = (await start_flow(hass))["result"]
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    data = {"push": True, "push_address": "127.0.0.2"}
    await hass.config_entries.options.async_configure(flow["flow_id"], data)
    await hass.async_block_till_done()
    cloud = await CloudConnection().open(integration_plug.server[1], "127.0.0.3")
    with patch.object(entry.runtime_data, "_publish") as publish:
        polls = integration_plug.commands.count(1292)
        assert await cloud.request(8, b"\x01") == b""  # a lie: the plug is off
        await asyncio.sleep(0.1)
        assert integration_plug.commands.count(1292) == polls + 1
        publish.assert_not_called()
    assert hass.states.get(ENTITY).state == "off"

    await poll(hass)  # the cooldown between two queries is over
    integration_plug.on = True
    await cloud.request(8, b"\x01")
    await asyncio.sleep(0.1)
    await poll(hass)
    assert hass.states.get(ENTITY).state == "on"
    cloud.writer.close()
