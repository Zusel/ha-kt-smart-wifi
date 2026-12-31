"""Local stand-in for the vendor cloud: plugs report changes here at once."""

import asyncio
from collections.abc import Callable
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


class PushServer:
    """Accept the connections of all plugs that report to Home Assistant."""

    def __init__(self) -> None:
        """Initialize the server."""
        self._callbacks: dict[str, Callable[[bool], None]] = {}
        self._lock = asyncio.Lock()
        self._server: asyncio.Server | None = None
        self.port = SERVER_PORT

    async def async_register(self, mac: str, callback: Callable[[bool], None]) -> None:
        """Listen for a plug; raises OSError if the port is taken."""
        async with self._lock:
            if self._server is None:
                self._server = await asyncio.start_server(
                    self._async_serve, "0.0.0.0", self.port, limit=HEADER_LEN + 4096
                )
                self.port = self._server.sockets[0].getsockname()[1]
            self._callbacks[mac] = callback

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
        try:
            while True:
                async with asyncio.timeout(IDLE_TIMEOUT):
                    raw = await reader.readexactly(HEADER_LEN)
                    header = parse_header(raw)
                    payload = await reader.readexactly(header.payload_len)
                callback = self._callbacks.get(header.mac)
                if callback is None:
                    _LOGGER.debug("Closing the connection of an unknown device")
                    return
                report = parse_report(payload, APP_KEY)
                data = self._answer(report, local_ip)
                if data is None:
                    _LOGGER.debug("Ignoring unknown report %s", report.command)
                    continue
                writer.write(build_report_answer(raw, report, data, APP_KEY))
                await writer.drain()
                if report.command == REPORT_STATE and report.data:
                    callback(report.data[0] == 1)
        except (OSError, asyncio.IncompleteReadError, ProtocolError) as err:
            # TimeoutError is an OSError.
            _LOGGER.debug("Connection of a plug ended: %s", err)
        finally:
            writer.close()

    def _answer(self, report: Report, local_ip: str) -> bytes | None:
        if report.command == REPORT_WORK_SERVER:
            return build_work_server(socket.inet_aton(local_ip), self.port)
        if report.command == REPORT_LOGIN:
            return bytes([len(APP_KEY)]) + APP_KEY.encode("ascii")
        if report.command == REPORT_KEEP_ALIVE:
            return build_keep_alive(KEEP_ALIVE, int(time.time()))
        if report.command in (REPORT_NAME, REPORT_STATE):
            return b""
        return None
