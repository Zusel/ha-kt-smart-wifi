"""Polling of a KT Smart WiFi plug."""

from __future__ import annotations

from dataclasses import dataclass, replace
import logging
import time

from homeassistant.components import network
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_MAC, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import KTClient, KTError, async_search
from .const import (
    APP_KEY,
    CONF_DEVICE_KEY,
    CONF_DEVICE_TYPE,
    DOMAIN,
    REDISCOVER_INTERVAL,
    SCAN_INTERVAL,
    TIMER_INTERVAL,
)
from .protocol import DeviceInfo

_LOGGER = logging.getLogger(__name__)

type KTConfigEntry = ConfigEntry[KTCoordinator]


@dataclass(frozen=True)
class PlugData:
    """What is known about a plug."""

    on: bool
    active_timers: int | None


async def async_broadcast_targets(hass: HomeAssistant) -> list[str]:
    """Return the broadcast addresses of the enabled networks."""
    return [str(addr) for addr in await network.async_get_ipv4_broadcast_addresses(hass)]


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
        self.client = KTClient(
            DeviceInfo(
                mac=entry.data[CONF_MAC],
                host=entry.data[CONF_HOST],
                device_type=entry.data[CONF_DEVICE_TYPE],
                name=entry.data[CONF_NAME],
                key=entry.data[CONF_DEVICE_KEY],
            ),
            APP_KEY,
        )
        self.firmware: str | None = None
        self._active_timers: int | None = None
        self._next_timer_read = 0.0
        self._countdown_end = 0.0
        self._next_search = 0.0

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
        await self.client.async_set_state(on)
        self._publish(on)

    async def async_turn_on_for(self, seconds: int) -> None:
        """Switch the plug on and let it switch itself off."""
        # First the countdown: if it fails, the plug must not stay on.
        await self.client.async_start_countdown(seconds, False)
        self._countdown_end = time.monotonic() + seconds
        await self.client.async_set_state(True)
        self._publish(True)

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
