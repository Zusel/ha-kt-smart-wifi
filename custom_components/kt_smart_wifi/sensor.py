"""Sensor platform for KT Smart WiFi plugs."""

from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import KTConfigEntry, KTCoordinator
from .entity import KTEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KTConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensor."""
    async_add_entities([KTActiveTimers(entry.runtime_data)])


class KTActiveTimers(KTEntity, SensorEntity):
    """Number of enabled timers that the plug runs on its own."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "active_timers"

    def __init__(self, coordinator: KTCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "active_timers")

    @property
    def available(self) -> bool:
        """Return whether the timers could be read."""
        return super().available and self.coordinator.data.active_timers is not None

    @property
    def native_value(self) -> int | None:
        """Return the number of enabled timers."""
        return self.coordinator.data.active_timers
