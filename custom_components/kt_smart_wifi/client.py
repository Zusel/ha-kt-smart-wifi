"""Network access to KT Smart WiFi devices."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import replace
import itertools

from .protocol import (
    BROADCAST_MAC,
    CMD_COUNTDOWN,
    CMD_COUNTDOWN_DELETE,
    CMD_COUNTDOWN_START,
    CMD_INFO,
    CMD_SEARCH,
    CMD_SERVER,
    CMD_SERVER_SET,
    CMD_STATUS,
    CMD_SWITCH,
    CMD_TIMERS,
    HEADER_LEN,
    DeviceInfo,
    ProtocolError,
    Response,
    build_countdown,
    build_request,
    build_server,
    count_active_timers,
    parse_firmware,
    parse_header,
    parse_response,
    parse_search_answer,
    parse_server,
)

UDP_PORT = 28530
TCP_PORT = 28536
REQUEST_TIMEOUT = 5.0
SEARCH_TIMEOUT = 3.0
SEARCH_REPEATS = 3
SEARCH_REPEAT_DELAY = 0.3
RESTART_TIMEOUT = 60.0
RESTART_POLL = 1.0

_sequence = itertools.cycle(range(1, 1025))
# Devices answer to a fixed UDP port, so only one search can run at a time.
_search_lock = asyncio.Lock()


class KTError(Exception):
    """Communication with a device failed."""


class _SearchProtocol(asyncio.DatagramProtocol):
    def __init__(self, app_key: str, wanted_mac: str | None) -> None:
        self._app_key = app_key
        self._wanted_mac = wanted_mac
        self.found: dict[str, DeviceInfo] = {}
        self.done = asyncio.Event()
        self.closed = asyncio.Event()

    def connection_lost(self, exc: Exception | None) -> None:
        self.closed.set()

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        try:
            device = parse_search_answer(data, self._app_key)
        except ProtocolError:
            return
        # The sender address is where the device can really be reached.
        self.found[device.mac] = replace(device, host=addr[0])
        if device.mac == self._wanted_mac:
            self.done.set()


async def async_search(
    app_key: str,
    targets: Iterable[str],
    *,
    mac: str | None = None,
    timeout: float = SEARCH_TIMEOUT,
    port: int = UDP_PORT,
    listen_port: int = UDP_PORT,
) -> list[DeviceInfo]:
    """Search devices; stop early once the device with the given MAC answers."""
    targets = list(targets)
    async with _search_lock:
        try:
            transport, protocol = await asyncio.get_running_loop().create_datagram_endpoint(
                lambda: _SearchProtocol(app_key, mac),
                local_addr=("0.0.0.0", listen_port),
                allow_broadcast=True,
            )
        except OSError as err:
            raise KTError(f"Cannot open UDP port {listen_port}: {err}") from err
        try:
            async with asyncio.timeout(timeout):
                for _ in range(SEARCH_REPEATS):
                    packet = build_request(
                        CMD_SEARCH, next(_sequence), app_key, mac=mac or BROADCAST_MAC
                    )
                    for target in targets:
                        transport.sendto(packet, (target, port))
                    await asyncio.sleep(SEARCH_REPEAT_DELAY)
                await protocol.done.wait()
        except TimeoutError:
            pass
        except ProtocolError as err:
            raise KTError(str(err)) from err
        finally:
            transport.close()
            # The port is only free for the next search once the socket is closed.
            await protocol.closed.wait()
    return [d for d in protocol.found.values() if mac is None or d.mac == mac]


class KTClient:
    """Talks to one device."""

    def __init__(self, device: DeviceInfo, app_key: str, *, port: int = TCP_PORT) -> None:
        """Initialize the client."""
        self.device = device
        self._app_key = app_key
        self._port = port
        self._lock = asyncio.Lock()

    async def async_get_state(self) -> bool:
        """Return whether the plug is on."""
        response = await self._async_request(CMD_STATUS)
        if not response.data:
            raise KTError("Status answer without state")
        return response.data[0] == 1

    async def async_set_state(self, on: bool) -> None:
        """Switch the plug."""
        await self._async_request(CMD_SWITCH, bytes([on]))

    async def async_get_firmware(self) -> str:
        """Return the firmware version."""
        response = await self._async_request(CMD_INFO)
        try:
            return parse_firmware(response.data)
        except ProtocolError as err:
            raise KTError(str(err)) from err

    async def async_get_active_timers(self) -> int:
        """Return how many timers stored in the plug are enabled."""
        return count_active_timers((await self._async_request(CMD_TIMERS)).data)

    async def async_get_server(self) -> tuple[str, int]:
        """Return host and port of the cloud server the plug reports to."""
        response = await self._async_request(CMD_SERVER)
        try:
            return parse_server(response.data)
        except ProtocolError as err:
            raise KTError(str(err)) from err

    async def async_set_server(self, host: str, port: int) -> None:
        """Change the cloud server the plug reports to.

        The plug restarts some seconds later and is off afterwards.
        """
        await self._async_request(CMD_SERVER_SET, build_server(host, port))

    async def async_restore_on(self) -> None:
        """Wait until the restart has switched the plug off, then switch it on."""
        try:
            async with asyncio.timeout(RESTART_TIMEOUT):
                while True:
                    await asyncio.sleep(RESTART_POLL)
                    try:
                        if not await self.async_get_state():
                            await self.async_set_state(True)
                            return
                    except KTError:
                        continue  # still restarting
        except TimeoutError:
            return

    async def async_has_countdown(self) -> bool:
        """Return whether a countdown is running."""
        return (await self._async_request(CMD_COUNTDOWN)).data[:1] not in (b"", b"\0")

    async def async_start_countdown(self, seconds: int, on: bool) -> None:
        """Let the plug switch itself after some time, replacing a running countdown."""
        await self.async_cancel_countdown()
        await self._async_request(CMD_COUNTDOWN_START, build_countdown(seconds, on))

    async def async_cancel_countdown(self) -> None:
        """Cancel a running countdown."""
        number = (await self._async_request(CMD_COUNTDOWN)).data[:1]
        if number and number != b"\0":
            await self._async_request(CMD_COUNTDOWN_DELETE, number)

    async def _async_request(self, command: int, data: bytes = b"") -> Response:
        async with self._lock:
            try:
                async with asyncio.timeout(REQUEST_TIMEOUT):
                    response = await self._async_exchange(command, data)
            except TimeoutError as err:
                raise KTError("Device did not answer in time") from err
            except (OSError, asyncio.IncompleteReadError, ProtocolError) as err:
                raise KTError(f"Request failed: {err}") from err
        if response.result != 0:
            raise KTError(f"Device rejected the request (code {response.result})")
        return response

    async def _async_exchange(self, command: int, data: bytes) -> Response:
        device = self.device
        sequence = next(_sequence)
        reader, writer = await asyncio.open_connection(device.host, self._port)
        try:
            writer.write(
                build_request(
                    command,
                    sequence,
                    device.key,
                    mac=device.mac,
                    device_type=device.device_type,
                    data=data,
                )
            )
            await writer.drain()
            while True:
                header = parse_header(await reader.readexactly(HEADER_LEN))
                payload = await reader.readexactly(header.payload_len)
                # In LAN mode the app reads answers with the app key.
                response = parse_response(payload, command, device.key, self._app_key)
                if response.sequence == sequence and response.command == command:
                    return response
        finally:
            writer.close()
