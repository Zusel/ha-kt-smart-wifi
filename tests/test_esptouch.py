"""Tests for the Wi-Fi pairing."""

import asyncio
import hashlib
from unittest.mock import patch

import pytest

from custom_components.kt_smart_wifi import esptouch


# Made by the encoder classes of the original app, compiled and run on their own.
@pytest.mark.parametrize(
    ("ssid", "password", "bssid", "ip", "count", "start", "digest"),
    [
        (
            "TestNetz",
            "geheim-123",
            "0A1B2C3D4E5F",
            (192, 168, 178, 20),
            99,
            [233, 296, 291, 216, 297, 194, 203, 298, 204, 163, 299, 58],
            "b184c91b05d882ce2f6b86eb4a0154ace3488a12c505a8d4c44e8dc4c1dffe92",
        ),
        (
            "Nätz",
            "",
            "FFEEDDCCBBAA",
            (10, 0, 0, 7),
            60,
            [248, 296, 246, 120, 297, 264, 241, 298, 257, 274, 299, 226],
            "23c5c7a1b2e4b985199ff5f8e89c58cc5bcab0876f3f68ef8147a179a42d3129",
        ),
        (
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ012345",
            "0123456789012345678901234567890123456789012345678901234567890ab",
            "001122334455",
            (172, 16, 5, 4),
            330,
            [78, 296, 240, 139, 297, 231, 119, 298, 223, 195, 299, 144],
            "e5f237df6b8930cae6bf1e44b764dba2d3f7f84ee8df72a43b8e7cd7dbc2303c",
        ),
    ],
)
def test_encoding_matches_app(ssid, password, bssid, ip, count, start, digest) -> None:
    lengths = esptouch.packet_lengths(
        ssid.encode(), password.encode(), bytes.fromhex(bssid), bytes(ip)
    )
    assert len(lengths) == count
    assert lengths[:12] == start
    assert hashlib.sha256(" ".join(map(str, lengths)).encode()).hexdigest() == digest


async def test_pairing_on_the_wire(socket_enabled: None) -> None:
    """A receiver sees guide and data packets; only a matching answer counts."""
    seen: list[int] = []
    loop = asyncio.get_running_loop()
    expected = esptouch.packet_lengths(b"TestNetz", b"geheim-123", bytes(6), bytes((127, 0, 0, 1)))

    class Receiver(asyncio.DatagramProtocol):
        def connection_made(self, transport):
            self.transport = transport

        def datagram_received(self, data, addr):
            seen.append(len(data))
            if len(seen) == 60:
                body = bytes.fromhex("A1B2C3D4E5F6") + bytes((10, 0, 0, 9))
                self.transport.sendto(b"\x00" + body, ("127.0.0.1", ack_port))
                self.transport.sendto(bytes([8 + 10 + 9]) + body, ("127.0.0.1", ack_port))

    probe, _ = await loop.create_datagram_endpoint(
        asyncio.DatagramProtocol, local_addr=("127.0.0.1", 0)
    )
    ack_port = probe.get_extra_info("sockname")[1]
    probe.close()
    await asyncio.sleep(0)
    receiver, _ = await loop.create_datagram_endpoint(Receiver, local_addr=("127.0.0.1", 0))
    with patch.object(esptouch, "GUIDE_TIME", 0.1):
        result = await esptouch.async_pair(
            "TestNetz",
            "geheim-123",
            "127.0.0.1",
            target=receiver.get_extra_info("sockname"),
            ack_port=ack_port,
            timeout=5,
        )
    receiver.close()
    assert result == esptouch.PairingResult("A1B2C3D4E5F6", "10.0.0.9")
    assert seen[:4] == [515, 514, 513, 512]
    data = [length for length in seen if length < 512]
    assert data == expected[: len(data)]
    assert len(data) > 12


async def test_pairing_timeout(socket_enabled: None) -> None:
    with pytest.raises(esptouch.PairingTimeout):
        await esptouch.async_pair(
            "TestNetz", "", "127.0.0.1", target=("127.0.0.1", 9), ack_port=0, timeout=0.2
        )
