"""Binary sensor platform for KT Smart WiFi plugs."""

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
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
    """Set up the binary sensor."""
    async_add_entities([KTPushConnection(entry.runtime_data)])


class KTPushConnection(KTEntity, BinarySensorEntity):
    """Whether the plug is connected to Home Assistant for instant updates."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "push_connection"

    def __init__(self, coordinator: KTCoordinator) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator, "push_connection")

    @property
    def is_on(self) -> bool:
        """Return whether the plug is connected."""
        return self.coordinator.push_connected
