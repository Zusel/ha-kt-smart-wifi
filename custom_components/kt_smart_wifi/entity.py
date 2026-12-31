"""Common parts of the KT Smart WiFi entities."""

from __future__ import annotations

from homeassistant.helpers.device_registry import (
    CONNECTION_NETWORK_MAC,
    DeviceInfo,
    format_mac,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import KTCoordinator


class KTEntity(CoordinatorEntity[KTCoordinator]):
    """Entity of a plug."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: KTCoordinator, key: str | None = None) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        mac = format_mac(coordinator.client.device.mac)
        self._attr_unique_id = f"{mac}_{key}" if key else mac
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, mac)},
            connections={(CONNECTION_NETWORK_MAC, mac)},
            manufacturer="Kangtai",
            model=f"WiFi plug (type {coordinator.client.device.device_type})",
            name=coordinator.config_entry.title,
            sw_version=coordinator.firmware,
        )
