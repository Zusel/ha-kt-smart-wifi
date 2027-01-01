"""Polling of a KT Smart WiFi plug."""

import asyncio
from dataclasses import dataclass, replace
import logging
import time
from typing import Any

from homeassistant.components import network
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_MAC, CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util.hass_dict import HassKey

from .client import KTClient, KTError, async_search
from .const import (
    APP_KEY,
    CONF_DEVICE_KEY,
    CONF_DEVICE_TYPE,
    CONF_ORIGINAL_SERVER,
    CONF_OWN_SERVER,
    CONF_PUSH,
    CONF_PUSH_ADDRESS,
    CONF_SERVER_CHANGED,
    DOMAIN,
    PUSH_CONNECT_TIMEOUT,
    REDISCOVER_INTERVAL,
    SCAN_INTERVAL,
    SERVER_CHANGE_INTERVAL,
    TIMER_INTERVAL,
)
from .protocol import DeviceInfo
from .push import PushCallbacks, PushServer

_LOGGER = logging.getLogger(__name__)

type KTConfigEntry = ConfigEntry[KTCoordinator]

PUSH_SERVER: HassKey[PushServer] = HassKey(DOMAIN)


@dataclass(frozen=True)
class PlugData:
    """What is known about a plug."""

    on: bool
    active_timers: int | None


async def async_broadcast_targets(hass: HomeAssistant) -> list[str]:
    """Return the broadcast addresses of the enabled networks."""
    return [str(addr) for addr in await network.async_get_ipv4_broadcast_addresses(hass)]


def create_client(entry: KTConfigEntry) -> KTClient:
    """Create the client for a config entry."""
    return KTClient(
        DeviceInfo(
            mac=entry.data[CONF_MAC],
            host=entry.data[CONF_HOST],
            device_type=entry.data[CONF_DEVICE_TYPE],
            name=entry.data[CONF_NAME],
            key=entry.data[CONF_DEVICE_KEY],
        ),
        APP_KEY,
    )


class KTCoordinator(DataUpdateCoordinator[PlugData]):
    """Poll one plug."""

    config_entry: KTConfigEntry

    def __init__(self, hass: HomeAssistant, entry: KTConfigEntry) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.title}",
            update_interval=SCAN_INTERVAL,
        )
        self.client = create_client(entry)
        self.firmware: str | None = None
        self._active_timers: int | None = None
        self._next_timer_read = 0.0
        self._countdown_end = 0.0
        self._next_search = 0.0
        self.push_connected = False
        self._push_deadline: float | None = None
        self._push_failed = False
        self._next_server_change = 0.0
        self._restore_task: asyncio.Task[None] | None = None

    async def _async_setup(self) -> None:
        try:
            self.firmware = await self.client.async_get_firmware()
        except KTError as err:
            _LOGGER.debug("Cannot read the firmware version: %s", err)

    async def _async_update_data(self) -> PlugData:
        on = await self._async_get_state()
        if time.monotonic() >= self._next_timer_read:
            self._next_timer_read = time.monotonic() + TIMER_INTERVAL
            try:
                self._active_timers = await self.client.async_get_active_timers()
            except KTError as err:
                _LOGGER.debug("Cannot read the timers: %s", err)
                self._active_timers = None
            await self._async_check_server()
        self._check_connection()
        return PlugData(on, self._active_timers)

    async def _async_get_state(self) -> bool:
        try:
            return await self.client.async_get_state()
        except KTError as err:
            if not await self._async_rediscover():
                raise UpdateFailed(str(err)) from err
        try:
            return await self.client.async_get_state()
        except KTError as err:
            raise UpdateFailed(str(err)) from err

    async def async_set_state(self, on: bool) -> None:
        """Switch the plug and publish the new state."""
        if time.monotonic() < self._countdown_end:
            # Otherwise the plug would still switch off after a later "turn on".
            await self.client.async_cancel_countdown()
            self._countdown_end = 0.0
        if not on:
            self._cancel_restore()
        await self.client.async_set_state(on)
        self._publish(on)

    async def async_turn_on_for(self, seconds: int) -> None:
        """Switch the plug on and let it switch itself off."""
        self._cancel_restore()
        # First the countdown: if it fails, the plug must not stay on.
        await self.client.async_start_countdown(seconds, False)
        self._countdown_end = time.monotonic() + seconds
        await self.client.async_set_state(True)
        self._publish(True)

    async def _async_check_server(self) -> None:
        """Let the plug report to Home Assistant, or to the vendor again."""
        data = self.config_entry.data
        try:
            if self.config_entry.options.get(CONF_PUSH):
                server = self.hass.data.setdefault(PUSH_SERVER, PushServer())
                await server.async_register(
                    data[CONF_MAC],
                    PushCallbacks(
                        host=lambda: self.client.device.host,
                        address_rewritten=bool(self.config_entry.options.get(CONF_PUSH_ADDRESS)),
                        state=self._handle_push,
                        unverified_state=self._handle_unverified_push,
                        connected=self._handle_connected,
                    ),
                )
                if self._push_deadline is None:
                    self._push_deadline = time.monotonic() + PUSH_CONNECT_TIMEOUT
                host = self.config_entry.options.get(
                    CONF_PUSH_ADDRESS
                ) or await network.async_get_source_ip(self.hass, self.client.device.host)
                server.address = host
                target = (host, server.port)
                current = await self.client.async_get_server()
                if current == target or await self._async_change_server(
                    target, None if self._is_own_server(current) else current
                ):
                    self._update_entry_data({CONF_OWN_SERVER: list(target)}, CONF_SERVER_CHANGED)
            elif original := data.get(CONF_ORIGINAL_SERVER):
                target = (original[0], original[1])
                if (
                    await self.client.async_get_server() == target
                    or await self._async_change_server(target)
                ):
                    self._update_entry_data({}, CONF_ORIGINAL_SERVER, CONF_OWN_SERVER)
        except (KTError, OSError, HomeAssistantError) as err:
            if not self._push_failed:
                _LOGGER.warning("Cannot change where the plug reports to: %s", err)
            self._push_failed = True
        else:
            self._push_failed = False

    def _is_own_server(self, server: tuple[str, int]) -> bool:
        """Return whether Home Assistant set this server, maybe under an old address."""
        data = self.config_entry.data
        if own := data.get(CONF_OWN_SERVER):
            return server == (own[0], own[1])
        return bool(data.get(CONF_SERVER_CHANGED))

    async def _async_change_server(
        self, target: tuple[str, int], original: tuple[str, int] | None = None
    ) -> bool:
        """Change the server and keep the plug on across its restart."""
        now = time.monotonic()
        # The restart would drop a countdown, so wait until it is over.
        if now < self._next_server_change or await self.client.async_has_countdown():
            return False
        self._next_server_change = now + SERVER_CHANGE_INTERVAL
        on = await self.client.async_get_state()
        if original and CONF_ORIGINAL_SERVER not in self.config_entry.data:
            # Remember it first, so it is undone even after a crash.
            self._update_entry_data({CONF_ORIGINAL_SERVER: list(original)})
        await self.client.async_set_server(*target)
        if on:
            self._restore_task = self.config_entry.async_create_background_task(
                self.hass, self.client.async_restore_on(), f"{DOMAIN} restore"
            )
        return True

    def _cancel_restore(self) -> None:
        if self._restore_task:
            self._restore_task.cancel()
            self._restore_task = None

    def _update_entry_data(self, changes: dict[str, Any], *removed: str) -> None:
        data = {k: v for k, v in self.config_entry.data.items() if k not in removed}
        self.hass.config_entries.async_update_entry(self.config_entry, data={**data, **changes})

    @callback
    def _handle_push(self, on: bool) -> None:
        if self.data is not None and (on != self.data.on or not self.last_update_success):
            self._publish(on)

    @callback
    def _handle_unverified_push(self) -> None:
        """Ask the plug itself, as the report may come from another device."""
        self.config_entry.async_create_background_task(
            self.hass, self.async_request_refresh(), f"{DOMAIN} verify"
        )

    @property
    def push_issue_id(self) -> str:
        """Return the ID of the repair issue."""
        return f"push_unreachable_{self.config_entry.entry_id}"

    def _check_connection(self) -> None:
        """Tell the user if the plug cannot reach Home Assistant."""
        if self._push_deadline is None or time.monotonic() < self._push_deadline:
            return
        server = self.hass.data[PUSH_SERVER]
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self.push_issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="push_unreachable",
            translation_placeholders={
                "name": self.config_entry.title,
                "address": server.address or "?",
                "port": str(server.port),
            },
        )

    @callback
    def _handle_connected(self, connected: bool) -> None:
        self._push_deadline = None if connected else time.monotonic() + PUSH_CONNECT_TIMEOUT
        if connected:
            ir.async_delete_issue(self.hass, DOMAIN, self.push_issue_id)
        if connected != self.push_connected:
            self.push_connected = connected
            self.async_update_listeners()

    async def async_stop_push(self) -> None:
        """Stop listening for reports of the plug."""
        if server := self.hass.data.get(PUSH_SERVER):
            await server.async_unregister(self.config_entry.data[CONF_MAC])
        ir.async_delete_issue(self.hass, DOMAIN, self.push_issue_id)

    def _publish(self, on: bool) -> None:
        self.async_set_updated_data(replace(self.data, on=on))

    async def _async_rediscover(self) -> bool:
        """Look for the plug under a new address or with a new key."""
        if time.monotonic() < self._next_search:
            return False
        self._next_search = time.monotonic() + REDISCOVER_INTERVAL
        data = self.config_entry.data
        try:
            found = await async_search(
                APP_KEY,
                [*await async_broadcast_targets(self.hass), data[CONF_HOST]],
                mac=data[CONF_MAC],
            )
        except KTError as err:
            _LOGGER.debug("Search failed: %s", err)
            return False
        if not found:
            return False
        device = found[0]
        old = self.client.device
        if (device.host, device.key) == (old.host, old.key):
            return False
        self.client.device = device
        self.hass.config_entries.async_update_entry(
            self.config_entry,
            data={**data, CONF_HOST: device.host, CONF_DEVICE_KEY: device.key},
        )
        return True
