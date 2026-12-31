"""Config flow for KT Smart WiFi."""

import asyncio
from ipaddress import IPv4Address
import re
from typing import TYPE_CHECKING, Any

import voluptuous as vol

from homeassistant.components import network
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST, CONF_MAC, CONF_NAME, CONF_PASSWORD
from homeassistant.core import callback
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .client import KTClient, KTError, async_search
from .const import (
    APP_KEY,
    CONF_BSSID,
    CONF_DEVICE_KEY,
    CONF_DEVICE_TYPE,
    CONF_PUSH,
    CONF_PUSH_ADDRESS,
    CONF_SSID,
    DOMAIN,
)
from .coordinator import PUSH_SERVER, async_broadcast_targets
from .esptouch import UNKNOWN_BSSID, PairingTimeout, async_pair
from .protocol import UNSUPPORTED_TYPES, DeviceInfo
from .push import async_port_free

# After joining, the plug needs some seconds before it answers searches.
SEARCHES_AFTER_PAIRING = 8

_PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def _parse_bssid(text: str) -> bytes | None:
    """Return the router address, or None if it is malformed."""
    if not text:
        return UNKNOWN_BSSID
    digits = re.sub(r"[:-]", "", text)
    return bytes.fromhex(digits) if re.fullmatch(r"[0-9A-Fa-f]{12}", digits) else None


def _is_ipv4(text: str) -> bool:
    try:
        IPv4Address(text)
    except ValueError:
        return False
    return True


class KTConfigFlow(ConfigFlow, domain=DOMAIN):
    """Find or pair a plug and add it."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._found: dict[str, DeviceInfo] = {}
        self._pair_task: asyncio.Task[DeviceInfo] | None = None
        self._pair_error: str | None = None
        self._ssid = ""
        self._bssid = ""

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> "KTOptionsFlow":
        """Return the options flow."""
        return KTOptionsFlow()

    @callback
    def async_remove(self) -> None:
        """Stop sending credentials when the dialog is closed."""
        if self._pair_task:
            self._pair_task.cancel()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask whether the plug is already in the Wi-Fi."""
        return self.async_show_menu(step_id="user", menu_options=["search", "pair"])

    async def async_step_search(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Search the network, or a given address."""
        errors: dict[str, str] = {}

        if user_input is not None:
            host = user_input.get(CONF_HOST, "").strip()
            targets = [host] if host else await async_broadcast_targets(self.hass)
            try:
                devices = await async_search(APP_KEY, targets)
            except KTError:
                errors["base"] = "search_failed"
            else:
                configured = self._async_current_ids()
                new = [d for d in devices if format_mac(d.mac) not in configured]
                self._found = {d.mac: d for d in new if d.device_type not in UNSUPPORTED_TYPES}
                if len(self._found) == 1:
                    return await self._async_add(next(iter(self._found.values())))
                if self._found:
                    return await self.async_step_pick()
                if new:
                    return self.async_abort(reason="unsupported_device")
                if devices:
                    return self.async_abort(reason="already_configured")
                errors["base"] = "no_devices_found"

        schema: dict[vol.Marker, Any] = {vol.Optional(CONF_HOST): str}
        return self.async_show_form(
            step_id="search",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(schema), {CONF_HOST: (user_input or {}).get(CONF_HOST)}
            ),
            errors=errors,
        )

    async def async_step_pick(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Let the user pick one of several plugs."""
        if user_input is not None:
            return await self._async_add(self._found[user_input[CONF_MAC]])
        names = {
            mac: f"{device.name or 'KT Smart WiFi'} ({device.host}, {format_mac(mac)})"
            for mac, device in self._found.items()
        }
        return self.async_show_form(
            step_id="pick", data_schema=vol.Schema({vol.Required(CONF_MAC): vol.In(names)})
        )

    async def async_step_pair(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the Wi-Fi the plug should join."""
        errors: dict[str, str] = {}
        if self._pair_error:
            errors["base"] = self._pair_error
            self._pair_error = None

        if user_input is not None:
            errors.clear()
            self._ssid = user_input[CONF_SSID]
            self._bssid = user_input.get(CONF_BSSID, "").strip()
            password = user_input.get(CONF_PASSWORD, "")
            bssid = _parse_bssid(self._bssid)
            if not 1 <= len(self._ssid.encode()) <= 32:
                errors[CONF_SSID] = "invalid_ssid"
            if password and not 8 <= len(password.encode()) <= 63:
                errors[CONF_PASSWORD] = "invalid_password"
            if bssid is None:
                errors[CONF_BSSID] = "invalid_bssid"
            if not errors:
                self._pair_task = self.hass.async_create_task(
                    self._async_pair(self._ssid, password, bssid), eager_start=False
                )
                return await self.async_step_pairing()

        schema: dict[vol.Marker, Any] = {
            vol.Required(CONF_SSID): str,
            vol.Optional(CONF_PASSWORD): _PASSWORD,
            vol.Optional(CONF_BSSID): str,
        }
        return self.async_show_form(
            step_id="pair",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(schema), {CONF_SSID: self._ssid, CONF_BSSID: self._bssid}
            ),
            errors=errors,
        )

    async def async_step_pairing(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show progress while the plug joins the Wi-Fi."""
        if TYPE_CHECKING:
            assert self._pair_task
        if not self._pair_task.done():
            return self.async_show_progress(
                step_id="pairing", progress_action="pairing", progress_task=self._pair_task
            )
        try:
            device = self._pair_task.result()
        except PairingTimeout:
            self._pair_error = "pairing_timeout"
        except KTError:
            self._pair_error = "pairing_failed"
        else:
            self._found = {device.mac: device}
        self._pair_task = None
        return self.async_show_progress_done(next_step_id="pair" if self._pair_error else "paired")

    async def async_step_paired(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Add the plug that was just paired."""
        device = next(iter(self._found.values()))
        if device.device_type in UNSUPPORTED_TYPES:
            return self.async_abort(reason="unsupported_device")
        return await self._async_add(device)

    async def _async_pair(self, ssid: str, password: str, bssid: bytes) -> DeviceInfo:
        local_ip = await network.async_get_source_ip(self.hass)
        paired = await async_pair(ssid, password, local_ip, bssid=bssid)
        targets = [paired.host, *await async_broadcast_targets(self.hass)]
        for _ in range(SEARCHES_AFTER_PAIRING):
            if found := await async_search(APP_KEY, targets, mac=paired.mac):
                return found[0]
        raise KTError("The paired plug does not answer")

    async def _async_add(self, device: DeviceInfo) -> ConfigFlowResult:
        await self.async_set_unique_id(format_mac(device.mac))
        self._abort_if_unique_id_configured(updates={CONF_HOST: device.host})
        try:
            await KTClient(device, APP_KEY).async_get_state()
        except KTError:
            return self.async_abort(reason="cannot_connect")
        name = device.name or f"KT Smart WiFi {device.mac[-6:]}"
        return self.async_create_entry(
            title=name,
            data={
                CONF_HOST: device.host,
                CONF_MAC: device.mac,
                CONF_NAME: name,
                CONF_DEVICE_TYPE: device.device_type,
                CONF_DEVICE_KEY: device.key,
            },
        )


class KTOptionsFlow(OptionsFlowWithReload):
    """Choose where the plug reports to."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the options."""
        errors: dict[str, str] = {}
        if user_input is not None:
            address = user_input.get(CONF_PUSH_ADDRESS, "").strip()
            user_input = {CONF_PUSH: user_input[CONF_PUSH], CONF_PUSH_ADDRESS: address}
            server = self.hass.data.get(PUSH_SERVER)
            running = server is not None and server.running
            if address and not _is_ipv4(address):
                errors[CONF_PUSH_ADDRESS] = "invalid_address"
            elif user_input[CONF_PUSH] and not running and not await async_port_free():
                errors["base"] = "port_in_use"
            else:
                return self.async_create_entry(data=user_input)
        schema = vol.Schema(
            {vol.Required(CONF_PUSH, default=False): bool, vol.Optional(CONF_PUSH_ADDRESS): str}
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                schema, user_input or self.config_entry.options
            ),
            errors=errors,
        )
