"""Test fixtures with a simulated plug."""

import asyncio
from collections.abc import AsyncGenerator
import struct
from unittest.mock import patch

import pytest

from custom_components.kt_smart_wifi import protocol as p
from custom_components.kt_smart_wifi.const import APP_KEY

DEVICE_KEY = "TestDevKey987654"
MAC = "A1B2C3D4E5F6"


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations: None) -> None:
    """Load the integration from custom_components."""


class FakePlug:
    """Plug on 127.0.0.1; its answers look like those of a real type 1 plug."""

    def __init__(self) -> None:
        self.on = False
        self.result = 0
        self.device_type = 1
        self.name = "Testdose"
        self.answer_key = DEVICE_KEY
        self.commands: list[int] = []
        self.timers = bytes.fromhex("01aa0c1e01000000 0255121400000000 0000000000000000")
        self.countdown = bytes(8)
        self.fail: set[int] = set()
        self.server = ("iot.kangtai.com.cn", 27531)
        self.udp_port = 0
        self.tcp_port = 0

    def _answer(self, kind: int, seq: int, cmd: int, result: int, data: bytes, key: str) -> bytes:
        body = p._encrypt(struct.pack(">HHHHB", seq, 9, 0x4249, cmd, result) + data, key)
        head = struct.pack(">BBBB", 2, kind, 0, self.device_type)
        return head + bytes.fromhex(MAC) + bytes(6) + struct.pack(">H", len(body)) + body

    def search_answer(self, request: bytes) -> bytes | None:
        try:
            plain = p._decrypt(request[18:], APP_KEY)
        except p.ProtocolError:
            return None
        seq, _, auth, cmd = struct.unpack_from(">HHHH", plain)
        if auth != 0x4B54 or cmd != p.CMD_SEARCH:
            return None
        name = self.name.encode() + b"\0\0"
        data = bytes.fromhex(MAC) + bytes([10, 0, 0, 9, 16]) + DEVICE_KEY.encode()
        return self._answer(3, seq, cmd, 0, data + bytes([len(name)]) + name, APP_KEY)

    async def handle_tcp(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await reader.readexactly(18)
            body = await reader.readexactly(struct.unpack(">H", head[16:])[0])
            plain = p._decrypt(body, DEVICE_KEY)
            seq, _, _, cmd = struct.unpack_from(">HHHH", plain)
            self.commands.append(cmd)
            if cmd == p.CMD_SWITCH and self.result == 0:
                self.on = plain[8] == 1
            data = bytes([self.on, 0])
            if cmd == p.CMD_INFO:
                data = bytes([1, 1, 6]) + bytes(17)
            elif cmd == p.CMD_TIMERS:
                data = self.timers
            elif cmd in (p.CMD_COUNTDOWN, p.CMD_COUNTDOWN_START, p.CMD_COUNTDOWN_DELETE):
                if cmd == p.CMD_COUNTDOWN_START and cmd not in self.fail:
                    self.countdown = b"\x01" + plain[9:16]
                elif cmd == p.CMD_COUNTDOWN_DELETE:
                    assert plain[8] == self.countdown[0] != 0
                    self.countdown = bytes(8)
                data = self.countdown
            elif cmd == p.CMD_SERVER:
                data = p.build_server(self.server[0] + "\0", self.server[1])
            elif cmd == p.CMD_SERVER_SET:
                self.server = p.parse_server(plain[8:])
                self.on = False  # the plug restarts
                data = b""
            # An unsolicited report must not be mistaken for the answer.
            writer.write(self._answer(3, 0, 1293, 0, b"\x01", self.answer_key))
            writer.write(
                self._answer(
                    3, seq, cmd, 1 if cmd in self.fail else self.result, data, self.answer_key
                )
            )
            await writer.drain()
        except (asyncio.IncompleteReadError, p.ProtocolError):
            pass
        finally:
            writer.close()


class CloudConnection:
    """Connection of a plug to its cloud server."""

    async def open(self, port: int, source: str = "127.0.0.1") -> "CloudConnection":
        self.reader, self.writer = await asyncio.open_connection(
            "127.0.0.1", port, local_addr=(source, 0)
        )
        return self

    async def request(self, cmd: int, data: bytes = b"", mac: str = MAC) -> bytes:
        body = p._encrypt(struct.pack(">HHHH", 7, 9, 0x4249, cmd) + data, APP_KEY)
        head = bytes([2, 2, 0, 1]) + bytes.fromhex(mac) + bytes(6)
        self.writer.write(head + struct.pack(">H", len(body)) + body)
        head = await self.reader.readexactly(18)
        assert head[:4] == bytes([2, 3, 0, 1])
        assert head[10:16].hex().upper() == mac
        body = await self.reader.readexactly(struct.unpack(">H", head[16:])[0])
        plain = p._decrypt(body, APP_KEY)
        assert struct.unpack_from(">HHHHB", plain) == (7, 9, 0x4249, cmd, 0)
        return plain[9:]


@pytest.fixture
async def plug(socket_enabled: None) -> AsyncGenerator[FakePlug]:
    """Run a simulated plug and point the client at it."""
    fake = FakePlug()
    loop = asyncio.get_running_loop()

    class Udp(asyncio.DatagramProtocol):
        def connection_made(self, transport):
            self.transport = transport

        def datagram_received(self, data, addr):
            if answer := fake.search_answer(data):
                self.transport.sendto(answer, addr)

    udp, _ = await loop.create_datagram_endpoint(Udp, local_addr=("127.0.0.1", 0))
    server = await asyncio.start_server(fake.handle_tcp, "127.0.0.1", 0)
    fake.udp_port = udp.get_extra_info("sockname")[1]
    fake.tcp_port = server.sockets[0].getsockname()[1]
    yield fake
    udp.close()
    server.close()


@pytest.fixture
def integration_plug(plug: FakePlug):
    """Let the integration itself reach the simulated plug."""
    from custom_components.kt_smart_wifi import client, config_flow, coordinator

    async def search(app_key, targets, *, mac=None):
        return await client.async_search(
            app_key, ["127.0.0.1"], mac=mac, timeout=1.2, port=plug.udp_port, listen_port=0
        )

    def make_client(device, app_key):
        return client.KTClient(device, app_key, port=plug.tcp_port)

    with (
        patch.object(config_flow, "async_search", search),
        patch.object(coordinator, "async_search", search),
        patch.object(config_flow, "KTClient", make_client),
        patch.object(coordinator, "KTClient", make_client),
    ):
        yield plug
