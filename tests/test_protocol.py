"""Tests for the packet format and network client."""

import pytest

from custom_components.kt_smart_wifi import client, protocol as p

from .conftest import APP_KEY, DEVICE_KEY, MAC, FakePlug

# Made with the OpenSSL command line tool, independently of protocol.py:
# plain 0001 0001 4B54 050B 01, AES-128-CBC, key = IV = "TestDevKey987654"
SWITCH_ON_PAYLOAD = "979f972f140d86983471d4b018cdc230"


def device(host: str = "127.0.0.1") -> p.DeviceInfo:
    return p.DeviceInfo(MAC, host, 1, "x", DEVICE_KEY)


def test_request_matches_reference() -> None:
    packet = p.build_request(p.CMD_SWITCH, 1, DEVICE_KEY, mac=MAC, data=b"\x01")
    assert packet.hex() == "02020001" + "02004b540001" + MAC.lower() + "0010" + SWITCH_ON_PAYLOAD


@pytest.mark.parametrize(
    "raw", [b"", b"\x02" * 17, b"\x01" + bytes(17), b"\x02" + bytes(17), b"\x02" + b"\xff" * 17]
)
def test_bad_header(raw: bytes) -> None:
    with pytest.raises(p.ProtocolError):
        p.parse_header(raw)


def test_truncated_search_answers(plug: FakePlug) -> None:
    answer = plug.search_answer(p.build_request(p.CMD_SEARCH, 1, APP_KEY))
    assert p.parse_search_answer(answer, APP_KEY).name == "Testdose"
    for length in range(len(answer)):
        with pytest.raises(p.ProtocolError):
            p.parse_search_answer(answer[:length], APP_KEY)


def test_keys_not_in_repr() -> None:
    assert DEVICE_KEY not in repr(device())


async def test_search(plug: FakePlug) -> None:
    found = await client.async_search(
        APP_KEY, ["127.0.0.1"], timeout=1, port=plug.udp_port, listen_port=0
    )
    assert found == [p.DeviceInfo(MAC, "127.0.0.1", 1, "Testdose", DEVICE_KEY)]


async def test_search_wrong_key(plug: FakePlug) -> None:
    assert not await client.async_search(
        "0123456789abcdef", ["127.0.0.1"], timeout=1, port=plug.udp_port, listen_port=0
    )


async def test_searches_in_a_row(plug: FakePlug) -> None:
    """The fixed UDP port must be free again when a search returns."""
    for _ in range(3):
        assert await client.async_search(APP_KEY, ["127.0.0.1"], timeout=0.4, port=plug.udp_port)


@pytest.mark.parametrize("answer_key", [DEVICE_KEY, APP_KEY])
async def test_switch_and_status(plug: FakePlug, answer_key: str) -> None:
    plug.answer_key = answer_key
    kt = client.KTClient(device(), APP_KEY, port=plug.tcp_port)
    assert await kt.async_get_state() is False
    await kt.async_set_state(True)
    assert plug.on
    assert await kt.async_get_state() is True
    await kt.async_set_state(False)
    assert not plug.on


async def test_errors(plug: FakePlug) -> None:
    kt = client.KTClient(device(), APP_KEY, port=plug.tcp_port)
    plug.result = 2
    with pytest.raises(client.KTError, match="code 2"):
        await kt.async_set_state(True)
    plug.answer_key = "0123456789abcdef"
    with pytest.raises(client.KTError):
        await kt.async_get_state()
    with pytest.raises(client.KTError):
        await client.KTClient(device(), APP_KEY, port=1).async_get_state()
