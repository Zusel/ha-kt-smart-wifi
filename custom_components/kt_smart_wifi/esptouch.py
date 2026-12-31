"""ESPTouch v1: hand Wi-Fi credentials to a plug in pairing mode.

The plug cannot read the network yet, but it sees the lengths of broadcast packets on
the air. The credentials are encoded in these lengths, so anyone in radio range who
records them can read the password too. Timing and encoding follow the Android app.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from .client import KTError

ACK_PORT = 18266
SEND_PORT = 7001
BROADCAST = "255.255.255.255"
UNKNOWN_BSSID = bytes(6)

PACKET_INTERVAL = 0.008
GUIDE_TIME = 2.0
DATA_TIME = 4.0
SEND_TIME = 20.0
TOTAL_TIME = 70.0

_GUIDE_LENGTHS = (515, 514, 513, 512)
_LENGTH_OFFSET = 40
_ACK_LEN = 11


class PairingTimeout(KTError):
    """No plug confirmed the credentials."""


@dataclass(frozen=True)
class PairingResult:
    """Plug that joined the network."""

    mac: str
    host: str


def _crc8(data: bytes) -> int:
    """CRC-8/MAXIM."""
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8C if crc & 1 else crc >> 1
    return crc


def _encode(value: int, index: int) -> list[int]:
    """Encode one byte as three packet lengths."""
    crc = _crc8(bytes((value, index)))
    return [
        ((crc & 0xF0) | value >> 4) + _LENGTH_OFFSET,
        (0x100 | index) + _LENGTH_OFFSET,
        ((crc & 0x0F) << 4 | value & 0x0F) + _LENGTH_OFFSET,
    ]


def packet_lengths(ssid: bytes, password: bytes, bssid: bytes, local_ip: bytes) -> list[int]:
    """Return the packet lengths that carry the credentials."""
    body = local_ip + password + ssid
    head = [len(body) + 5, len(password), _crc8(ssid), _crc8(bssid)]
    checksum = 0
    for byte in (*head, *body):
        checksum ^= byte
    total = len(body) + 5
    units = [_encode(value, index) for index, value in enumerate((*head, checksum, *body))]

    # The router address is spread over the packets for faster detection.
    position = 5
    for offset, byte in enumerate(bssid):
        units.insert(position, _encode(byte, total + offset))
        position += 4
    return [length for unit in units for length in unit]


class _AckProtocol(asyncio.DatagramProtocol):
    def __init__(self, expected: int) -> None:
        self._expected = expected
        self.result: asyncio.Future[PairingResult] = asyncio.get_running_loop().create_future()

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        if len(data) == _ACK_LEN and data[0] == self._expected and not self.result.done():
            self.result.set_result(
                PairingResult(data[1:7].hex().upper(), ".".join(str(part) for part in data[7:]))
            )


async def _async_send(transport: asyncio.DatagramTransport, target, lengths: list[int]) -> None:
    loop = asyncio.get_running_loop()
    end = loop.time() + SEND_TIME
    position = 0
    while loop.time() < end:
        guide_end = loop.time() + GUIDE_TIME
        while loop.time() < guide_end:
            for length in _GUIDE_LENGTHS:
                transport.sendto(b"1" * length, target)
                await asyncio.sleep(PACKET_INTERVAL)
        data_end = loop.time() + DATA_TIME
        while loop.time() < data_end:
            for length in lengths[position : position + 3]:
                transport.sendto(b"1" * length, target)
                await asyncio.sleep(PACKET_INTERVAL)
            position = (position + 3) % len(lengths)


async def async_pair(
    ssid: str,
    password: str,
    local_ip: str,
    *,
    bssid: bytes = UNKNOWN_BSSID,
    target: tuple[str, int] = (BROADCAST, SEND_PORT),
    ack_port: int = ACK_PORT,
    timeout: float = TOTAL_TIME,
) -> PairingResult:
    """Send the credentials until a plug confirms them."""
    raw_ssid, raw_password = ssid.encode(), password.encode()
    lengths = packet_lengths(
        raw_ssid, raw_password, bssid, bytes(int(part) for part in local_ip.split("."))
    )
    loop = asyncio.get_running_loop()
    receiver = sender = task = None
    try:
        receiver, protocol = await loop.create_datagram_endpoint(
            lambda: _AckProtocol((len(raw_ssid) + len(raw_password) + 9) & 0xFF),
            local_addr=("0.0.0.0", ack_port),
        )
        sender, _ = await loop.create_datagram_endpoint(
            asyncio.DatagramProtocol, local_addr=(local_ip, 0), allow_broadcast=True
        )
        task = asyncio.create_task(_async_send(sender, target, lengths))
        async with asyncio.timeout(timeout):
            return await protocol.result
    except TimeoutError as err:
        raise PairingTimeout("No plug confirmed the credentials") from err
    except OSError as err:
        raise KTError(f"Cannot send the credentials: {err}") from err
    finally:
        if task:
            task.cancel()
        for transport in (receiver, sender):
            if transport:
                transport.close()
