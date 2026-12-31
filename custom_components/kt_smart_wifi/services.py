"""Actions of the KT Smart WiFi integration."""

from datetime import timedelta

import voluptuous as vol

from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv, service

from .const import DOMAIN
from .protocol import MAX_COUNTDOWN

ATTR_DURATION = "duration"
SERVICE_TURN_ON_FOR = "turn_on_for"


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions."""
    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        SERVICE_TURN_ON_FOR,
        entity_domain=SWITCH_DOMAIN,
        schema={
            vol.Required(ATTR_DURATION): vol.All(
                cv.time_period,
                vol.Range(min=timedelta(seconds=1), max=timedelta(seconds=MAX_COUNTDOWN)),
            )
        },
        func="async_turn_on_for",
    )
