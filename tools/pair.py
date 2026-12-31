#!/usr/bin/env python3
"""Pair a plug from this computer, then find it and read its status. Never switches it.

Usage: tools/pair.py            pair a plug in pairing mode
       tools/pair.py --search   only look for plugs that are already in the network
"""

import asyncio
from getpass import getpass
import importlib
from pathlib import Path
import re
import socket
import subprocess
import sys
import types

PACKAGE = Path(__file__).resolve().parent.parent / "custom_components/kt_smart_wifi"
# Load the modules without the package's __init__, which needs Home Assistant.
stub = types.ModuleType("kt")
stub.__path__ = [str(PACKAGE)]
sys.modules["kt"] = stub
client = importlib.import_module("kt.client")
esptouch = importlib.import_module("kt.esptouch")
APP_KEY = importlib.import_module("kt.const").APP_KEY

BROADCAST = "255.255.255.255"


def local_ip() -> str:
    """Return the address of the default network interface."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(("192.0.2.1", 9))  # sends nothing
        return sock.getsockname()[0]


def access_points() -> list[tuple[bool, str, str, int, int]]:
    """Return (in use, SSID, BSSID, MHz, signal) as seen by NetworkManager."""
    fields = "IN-USE,BSSID,FREQ,SIGNAL,SSID"
    try:
        out = subprocess.run(
            ["nmcli", "-t", "-f", fields, "device", "wifi", "list", "--rescan", "yes"],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    found = []
    for line in out.splitlines():
        parts = [part.replace("\\:", ":") for part in re.split(r"(?<!\\):", line, maxsplit=4)]
        if len(parts) == 5:
            found.append(
                (parts[0] == "*", parts[4], parts[1], int(parts[2].split()[0]), int(parts[3]))
            )
    return found


async def show_plugs(mac: str | None = None, tries: int = 1) -> bool:
    """Search plugs and print their status."""
    for _ in range(tries):
        devices = await client.async_search(APP_KEY, [BROADCAST], mac=mac)
        if devices:
            break
    for device in devices:
        print(f"Gefunden: {device.name or '(ohne Namen)'}, {device.host}, Typ {device.device_type}")
        try:
            state = await client.KTClient(device, APP_KEY).async_get_state()
        except client.KTError as err:
            print(f"  Status nicht lesbar: {err}")
        else:
            print(f"  Status: {'AN' if state else 'AUS'}")
    return bool(devices)


async def main() -> int:
    """Run the tool."""
    if "--search" in sys.argv[1:]:
        if await show_plugs():
            return 0
        print("Keine Steckdose hat geantwortet.")
        return 1

    points = access_points()
    current = next((point[1] for point in points if point[0]), "")
    ssid = input(f"WLAN-Name [{current}]: ") or current
    near = [point for point in points if point[1] == ssid and point[3] < 3000]
    bssid = esptouch.UNKNOWN_BSSID
    if near:
        bssid = bytes.fromhex(max(near, key=lambda point: point[4])[2].replace(":", ""))
    else:
        print("Hinweis: Dieses WLAN ist hier nicht auf 2,4 GHz zu sehen.")
    password = getpass("WLAN-Passwort (wird nicht angezeigt oder gespeichert): ")
    print("Sende Zugangsdaten, das dauert bis zu 70 Sekunden ...")
    result = await esptouch.async_pair(ssid, password, local_ip(), bssid=bssid)
    print(f"Steckdose ist im WLAN: {result.host}")
    if not await show_plugs(result.mac, tries=8):
        print("Sie antwortet aber nicht auf die Suche.")
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except (client.KTError, OSError) as error:
        sys.exit(f"Fehler: {error}")
    except KeyboardInterrupt:
        sys.exit("\nAbgebrochen.")
