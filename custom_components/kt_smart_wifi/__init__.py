"""The KT Smart WiFi integration."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .coordinator import KTConfigEntry, KTCoordinator
from .services import async_setup_services

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.SENSOR, Platform.SWITCH]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions, so they exist even while a plug is offline."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: KTConfigEntry) -> bool:
    """Set up a plug."""
    coordinator = KTCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: KTConfigEntry) -> bool:
    """Unload a plug."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
