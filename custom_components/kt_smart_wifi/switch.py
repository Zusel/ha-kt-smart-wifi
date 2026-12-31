"""Switch platform for KT Smart WiFi plugs."""

from __future__ import annotations

from collections.abc import Awaitable
from datetime import timedelta
from typing import Any

import voluptuous as vol

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, entity_platform
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .client import KTError
from .const import DOMAIN
from .coordinator import KTConfigEntry
from .entity import KTEntity
from .protocol import MAX_COUNTDOWN

PARALLEL_UPDATES = 1

ATTR_DURATION = "duration"
SERVICE_TURN_ON_FOR = "turn_on_for"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KTConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switch."""
    async_add_entities([KTSwitch(entry.runtime_data)])
    entity_platform.async_get_current_platform().async_register_entity_service(
        SERVICE_TURN_ON_FOR,
        {
            vol.Required(ATTR_DURATION): vol.All(
                cv.time_period,
                vol.Range(min=timedelta(seconds=1), max=timedelta(seconds=MAX_COUNTDOWN)),
            )
        },
        "async_turn_on_for",
    )


class KTSwitch(KTEntity, SwitchEntity):
    """The relay of a plug."""

    _attr_device_class = SwitchDeviceClass.OUTLET
    _attr_name = None

    @property
    def is_on(self) -> bool:
        """Return whether the plug is on."""
        return self.coordinator.data.on

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the plug on."""
        await self._async_call(self.coordinator.async_set_state(True))

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the plug off."""
        await self._async_call(self.coordinator.async_set_state(False))

    async def async_turn_on_for(self, duration: timedelta) -> None:
        """Turn the plug on; it turns itself off after the duration."""
        await self._async_call(self.coordinator.async_turn_on_for(int(duration.total_seconds())))

    async def _async_call(self, action: Awaitable[None]) -> None:
        try:
            await action
        except KTError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="switch_failed",
                translation_placeholders={"error": str(err)},
            ) from err
