"""Local stand-in for the vendor cloud: plugs report changes here at once."""

import asyncio
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
import logging
import socket
import time

from .const import APP_KEY
from .protocol import (
    HEADER_LEN,
    REPORT_KEEP_ALIVE,
    REPORT_LOGIN,
    REPORT_NAME,
    REPORT_STATE,
    REPORT_WORK_SERVER,
    ProtocolError,
    Report,
    build_keep_alive,
    build_report_answer,
    build_work_server,
    parse_header,
    parse_report,
)

_LOGGER = logging.getLogger(__name__)

SERVER_PORT = 27531
KEEP_ALIVE = 30  # seconds
IDLE_TIMEOUT = 3 * KEEP_ALIVE


async def async_port_free() -> bool:
    """Return whether the server could listen on its port."""
    try:
        server = await asyncio.start_server(lambda r, w: w.close(), "0.0.0.0", SERVER_PORT)
    except OSError:
        return False
    server.close()
    return True


@dataclass(frozen=True)
class PushCallbacks:
    """What to call for a plug."""

    host: Callable[[], str]
    # In a container without the host network, Docker may hide the address of the plug.
    address_rewritten: bool
    state: Callable[[bool], None]
    unverified_state: Callable[[], None]
    connected: Callable[[bool], None]


class PushServer:
    """Accept the connections of all plugs that report to Home Assistant."""

    def __init__(self) -> None:
        """Initialize the server."""
        self._callbacks: dict[str, PushCallbacks] = {}
        self._connections: Counter[str] = Counter()
        self._lock = asyncio.Lock()
        self._server: asyncio.Server | None = None
        self.port = SERVER_PORT
        # Where plugs reach Home Assistant; differs from the local address in a container.
        self.address: str | None = None

    @property
    def running(self) -> bool:
        """Return whether the server is listening."""
        return self._server is not None

    async def async_register(self, mac: str, callbacks: PushCallbacks) -> None:
        """Listen for a plug; raises OSError if the port is taken."""
        async with self._lock:
            if self._server is None:
                self._server = await asyncio.start_server(
                    self._async_serve, "0.0.0.0", self.port, limit=HEADER_LEN + 4096
                )
                self.port = self._server.sockets[0].getsockname()[1]
            self._callbacks[mac] = callbacks

    async def async_unregister(self, mac: str) -> None:
        """Stop listening for a plug, and altogether after the last one."""
        async with self._lock:
            self._callbacks.pop(mac, None)
            if self._server and not self._callbacks:
                self._server.close()
                self._server.close_clients()
                self._server = None

    async def _async_serve(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        local_ip = writer.get_extra_info("sockname")[0]
        peer = writer.get_extra_info("peername")[0]
        mac: str | None = None
        try:
            while True:
                async with asyncio.timeout(IDLE_TIMEOUT):
                    raw = await reader.readexactly(HEADER_LEN)
                    header = parse_header(raw)
                    payload = await reader.readexactly(header.payload_len)
                callbacks = self._callbacks.get(header.mac)
                if callbacks is None or mac not in (None, header.mac):
                    _LOGGER.debug("Closing the connection of an unknown device")
                    return
                # The MAC address is no secret, so the sender must also have the plug's address.
                verified = peer == callbacks.host()
                if not verified and not callbacks.address_rewritten:
                    _LOGGER.debug("Closing a connection from %s, which is not the plug", peer)
                    return
                report = parse_report(payload, APP_KEY)
                if mac is None and report.command != REPORT_WORK_SERVER:
                    # The plug asks for the work server on a separate connection.
                    mac = header.mac
                    self._count(mac, 1)
                data = self._answer(report, local_ip)
                if data is None:
                    _LOGGER.debug("Ignoring unknown report %s", report.command)
                    continue
                writer.write(build_report_answer(raw, report, data, APP_KEY))
                await writer.drain()
                if report.command == REPORT_STATE and report.data:
                    if verified:
                        callbacks.state(report.data[0] == 1)
                    else:
                        callbacks.unverified_state()
        except (OSError, asyncio.IncompleteReadError, ProtocolError) as err:
            # TimeoutError is an OSError.
            _LOGGER.debug("Connection of a plug ended: %s", err)
        finally:
            writer.close()
            if mac is not None:
                self._count(mac, -1)

    def _count(self, mac: str, change: int) -> None:
        # After a restart of the plug, old connections stay open for a while.
        self._connections[mac] += change
        if callbacks := self._callbacks.get(mac):
            callbacks.connected(self._connections[mac] > 0)

    def _answer(self, report: Report, local_ip: str) -> bytes | None:
        if report.command == REPORT_WORK_SERVER:
            return build_work_server(socket.inet_aton(self.address or local_ip), self.port)
        if report.command == REPORT_LOGIN:
            return bytes([len(APP_KEY)]) + APP_KEY.encode("ascii")
        if report.command == REPORT_KEEP_ALIVE:
            return build_keep_alive(KEEP_ALIVE, int(time.time()))
        if report.command in (REPORT_NAME, REPORT_STATE):
            return b""
        return None
