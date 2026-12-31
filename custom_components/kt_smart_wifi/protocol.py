"""Packet format of KT Smart WiFi devices (no I/O).

Derived from the Android app and checked against a type 1 plug.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import struct

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

HEADER_LEN = 18
MAX_PAYLOAD = 4096
KEY_LEN = 16

CMD_SEARCH = 1035
CMD_SWITCH = 1291
CMD_STATUS = 1292
CMD_INFO = 1040
CMD_SERVER_SET = 1042
CMD_SERVER = 1044
CMD_TIMERS = 1294
CMD_COUNTDOWN = 1298
CMD_COUNTDOWN_START = 1299
CMD_COUNTDOWN_DELETE = 1300

# Requests a plug sends to its cloud server.
REPORT_WORK_SERVER = 1
REPORT_LOGIN = 2
REPORT_KEEP_ALIVE = 3
REPORT_NAME = 4
REPORT_STATE = 8

MAX_COUNTDOWN = 0xFFFF  # seconds

BROADCAST_MAC = "FFFFFFFFFFFF"
# Locally administered address; the app sends its phone's MAC here.
CLIENT_MAC = "02004B540001"
DEFAULT_TYPE = 1

# RF gateways, curtains, garage doors, dimmers and lamps need other commands.
UNSUPPORTED_TYPES = frozenset({3, 7, 8, 13, 17, 18, 19, 20, 43, 47, 50})

_HEADER = struct.Struct(">BBBB6s6sH")
_REQUEST = struct.Struct(">HHHH")
_RESPONSE = struct.Struct(">HHHHB")
_PROTOCOL_VERSION = 1
_AUTH_CODE = 0x4B54  # "KT"


class ProtocolError(Exception):
    """A packet is malformed or cannot be decrypted."""


@dataclass(frozen=True)
class Header:
    """Plain-text packet header."""

    device_type: int
    mac: str
    payload_len: int


@dataclass(frozen=True)
class Response:
    """Decrypted answer of a device."""

    sequence: int
    command: int
    result: int
    data: bytes = field(repr=False)


@dataclass(frozen=True)
class Report:
    """Decrypted request of a plug to its cloud server."""

    sequence: int
    version: int
    auth: int
    command: int
    data: bytes = field(repr=False)


@dataclass(frozen=True)
class DeviceInfo:
    """Device as described by its search answer."""

    mac: str
    host: str
    device_type: int
    name: str
    key: str = field(repr=False)


def is_valid_key(key: str) -> bool:
    """Return whether the key can be used for AES-128."""
    return key.isascii() and len(key) == KEY_LEN


def _cipher(key: str) -> Cipher:
    if not is_valid_key(key):
        raise ProtocolError("Invalid key")
    raw = key.encode("ascii")
    # The devices use the key as IV as well.
    return Cipher(algorithms.AES(raw), modes.CBC(raw))


def _encrypt(data: bytes, key: str) -> bytes:
    padder = padding.PKCS7(128).padder()
    encryptor = _cipher(key).encryptor()
    return encryptor.update(padder.update(data) + padder.finalize()) + encryptor.finalize()


def _decrypt(data: bytes, key: str) -> bytes:
    decryptor = _cipher(key).decryptor()
    unpadder = padding.PKCS7(128).unpadder()
    try:
        plain = decryptor.update(data) + decryptor.finalize()
        return unpadder.update(plain) + unpadder.finalize()
    except ValueError as err:
        raise ProtocolError("Cannot decrypt payload") from err


def build_request(
    command: int,
    sequence: int,
    key: str,
    *,
    mac: str = BROADCAST_MAC,
    device_type: int = DEFAULT_TYPE,
    data: bytes = b"",
) -> bytes:
    """Build an encrypted request."""
    payload = _encrypt(_REQUEST.pack(sequence, _PROTOCOL_VERSION, _AUTH_CODE, command) + data, key)
    header = _HEADER.pack(
        2, 2, 0, device_type, bytes.fromhex(CLIENT_MAC), bytes.fromhex(mac), len(payload)
    )
    return header + payload


def parse_header(raw: bytes) -> Header:
    """Parse the plain-text header."""
    if len(raw) < HEADER_LEN:
        raise ProtocolError("Packet too short")
    version, _, _, device_type, mac, _, length = _HEADER.unpack_from(raw)
    if version != 2:
        raise ProtocolError("Unknown packet version")
    if not 0 < length <= MAX_PAYLOAD:
        raise ProtocolError("Invalid payload length")
    return Header(device_type, mac.hex().upper(), length)


def parse_response(payload: bytes, command: int, *keys: str) -> Response:
    """Decrypt an answer, preferring the key that yields the expected command.

    A wrong key passes the padding check about once in 256 packets.
    """
    other: Response | None = None
    for key in keys:
        try:
            plain = _decrypt(payload, key)
        except ProtocolError:
            continue
        if len(plain) < _RESPONSE.size:
            continue
        sequence, _, _, answered, result = _RESPONSE.unpack_from(plain)
        response = Response(sequence, answered, result, plain[_RESPONSE.size :])
        if answered == command:
            return response
        other = other or response
    if other is None:
        raise ProtocolError("Cannot decrypt payload")
    return other


def parse_firmware(data: bytes) -> str:
    """Return the firmware version of an info answer."""
    if len(data) < 3:
        raise ProtocolError("Info answer too short")
    return ".".join(str(part) for part in data[:3])


def count_active_timers(data: bytes) -> int:
    """Count the enabled entries of a timer list (8 bytes each: number, flags, ...)."""
    return sum(1 for i in range(0, len(data) - 7, 8) if data[i] and data[i + 1] & 0x80)


def build_countdown(seconds: int, on: bool) -> bytes:
    """Build the data that starts a countdown to a switch action."""
    return struct.pack(">BHB4x", 0, seconds, on)


def parse_server(data: bytes) -> tuple[str, int]:
    """Return host and port of the cloud server a plug reports to."""
    if len(data) < 3 or len(data) < 3 + data[2]:
        raise ProtocolError("Server answer too short")
    host = data[3 : 3 + data[2]].split(b"\0")[0].decode("ascii", "replace")
    return host, int.from_bytes(data[:2], "big")


def build_server(host: str, port: int) -> bytes:
    """Build the data that sets the cloud server."""
    raw = host.encode("ascii")
    return struct.pack(">HB", port, len(raw)) + raw


def parse_report(payload: bytes, key: str) -> Report:
    """Decrypt what a plug sends to its cloud server."""
    plain = _decrypt(payload, key)
    if len(plain) < _REQUEST.size:
        raise ProtocolError("Report too short")
    return Report(*_REQUEST.unpack_from(plain), plain[_REQUEST.size :])


def build_report_answer(raw_header: bytes, report: Report, data: bytes, key: str) -> bytes:
    """Build the answer of the cloud server."""
    _, _, _, device_type, plug, server, _ = _HEADER.unpack_from(raw_header)
    head = _RESPONSE.pack(report.sequence, report.version, report.auth, report.command, 0)
    payload = _encrypt(head + data, key)
    return _HEADER.pack(2, 3, 0, device_type, server, plug, len(payload)) + payload


def build_work_server(ip: bytes, port: int) -> bytes:
    """Build the data that tells a plug where to log in."""
    return struct.pack(">4sH", ip, port)


def build_keep_alive(interval: int, now: int) -> bytes:
    """Build the keep-alive data; it also sets the clock of the plug."""
    return struct.pack(">HQ", interval, now)


def parse_search_answer(packet: bytes, app_key: str) -> DeviceInfo:
    """Parse a complete search answer."""
    header = parse_header(packet)
    payload = packet[HEADER_LEN : HEADER_LEN + header.payload_len]
    if len(payload) != header.payload_len:
        raise ProtocolError("Packet too short")
    response = parse_response(payload, CMD_SEARCH, app_key)
    if response.command != CMD_SEARCH or response.result != 0:
        raise ProtocolError("Not a search answer")

    data = response.data
    if len(data) < 11:
        raise ProtocolError("Search answer too short")
    key_end = 11 + data[10]
    if len(data) <= key_end:
        raise ProtocolError("Search answer too short")
    name_end = key_end + 1 + data[key_end]
    if len(data) < name_end:
        raise ProtocolError("Search answer too short")
    try:
        key = data[11:key_end].decode("ascii")
    except UnicodeDecodeError as err:
        raise ProtocolError("Invalid device key") from err
    if not is_valid_key(key):
        raise ProtocolError("Invalid device key")
    return DeviceInfo(
        mac=data[:6].hex().upper(),
        host=".".join(str(part) for part in data[6:10]),
        device_type=header.device_type,
        name=data[key_end + 1 : name_end].split(b"\0")[0].decode("utf-8", "replace").strip(),
        key=key,
    )
