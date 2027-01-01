"""The KT Smart WiFi integration."""

import logging

from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .client import KTError
from .const import CONF_ORIGINAL_SERVER, DOMAIN
from .coordinator import KTConfigEntry, KTCoordinator, create_client
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR, Platform.SWITCH]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions, so they exist even while a plug is offline."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: KTConfigEntry) -> bool:
    """Set up a plug."""
    coordinator = KTCoordinator(hass, entry)

    async def stop_push(_: Event | None = None) -> None:
        await coordinator.async_stop_push()

    # Also runs if the setup fails after the plug was registered.
    entry.async_on_unload(stop_push)
    entry.async_on_unload(hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, stop_push))
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: KTConfigEntry) -> bool:
    """Unload a plug."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: KTConfigEntry) -> None:
    """Let the plug report to its original server again."""
    if not (original := entry.data.get(CONF_ORIGINAL_SERVER)):
        return
    target = (original[0], original[1])
    client = create_client(entry)
    try:
        if await client.async_get_server() == target:
            return
        on = await client.async_get_state()
        await client.async_set_server(*target)
        if on:
            hass.async_create_background_task(client.async_restore_on(), f"{DOMAIN} restore")
    except KTError as err:
        _LOGGER.warning("The plug still reports to Home Assistant: %s", err)
