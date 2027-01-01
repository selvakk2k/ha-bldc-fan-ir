"""Platform for Superfan & Multi-Brand BLDC Fan integration."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

import voluptuous as vol

from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_platform
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .const import (
    BACKEND_INFRARED,
    BACKEND_REMOTE,
    CONF_AVAILABILITY_ENTITY_ID,
    CONF_AVAILABILITY_TOPIC,
    CONF_BACKEND,
    CONF_BOOT_DELAY,
    CONF_EMITTER_ENTITY_ID,
    CONF_FAN_MODEL,
    CONF_IR_FORMAT,
    CONF_POWER_SWITCH,
    CONF_RECEIVER_ENTITY_ID,
    DEFAULT_BOOT_DELAY,
    DOMAIN,
    IR_FORMAT_AUTO,
    IR_FORMAT_BROADLINK,
    IR_FORMAT_PRONTO,
    IR_FORMAT_RAW,
    IR_FORMAT_TASMOTA,
    IR_FORMAT_TUYA,
    MODEL_ATOMBERG,
    MODEL_T10,
    MODEL_T12_6,
    NON_RESYNCABLE_ACTIONS,
    SPEED_MAP_6,
    SPEED_MAP_5,
    SPEED_MAP_3,
)
from .ir import SuperfanNEC
from .utils import (
    emitter_available,
    get_manufacturer,
    is_blaster_available_by_sensor,
    is_esphome_2026_10_or_newer,
    is_mqtt_topic,
)

_LOGGER = logging.getLogger(__name__)

ATOMBERG_PRESET_MODES = ["Sleep Mode", "Timer", "LED Light"]

SUPERFAN_T10_PRESET_MODES = [
    "Breeze Mode",
    "Speed Adjust",
    "2hr Timer",
    "6hr Timer",
]

SUPERFAN_T12_6_PRESET_MODES = [
    "Breeze Mode",
    "Eco Mode",
    "Reverse Mode",
    "Wellness Mode",
    "AC Mix",
    "Speed Adjust",
    "2hr Timer",
    "6hr Timer",
]

# Only remember presets that represent an active running fan mode (never toggles/timers)
RESUMABLE_PRESET_MODES = frozenset({
    "Breeze Mode",
    "Eco Mode",
    "Reverse Mode",
    "Sleep Mode",
    "Wellness Mode",
    "AC Mix",
})


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Fan from a config entry."""
    fan_model = entry.options.get(CONF_FAN_MODEL, entry.data.get(CONF_FAN_MODEL, MODEL_T10))
    ir_format = entry.options.get(CONF_IR_FORMAT, entry.data.get(CONF_IR_FORMAT))
    if not ir_format:
        old_backend = entry.data.get(CONF_BACKEND)
        if old_backend == BACKEND_INFRARED:
            ir_format = IR_FORMAT_RAW
        elif old_backend == BACKEND_REMOTE:
            ir_format = IR_FORMAT_TUYA
        else:
            ir_format = IR_FORMAT_AUTO

    emitter_id = entry.options.get(
        CONF_EMITTER_ENTITY_ID, entry.data.get(CONF_EMITTER_ENTITY_ID)
    )
    receiver_id = entry.options.get(
        CONF_RECEIVER_ENTITY_ID, entry.data.get(CONF_RECEIVER_ENTITY_ID)
    )
    power_switch = entry.options.get(
        CONF_POWER_SWITCH, entry.data.get(CONF_POWER_SWITCH)
    )
    availability_id = entry.options.get(
        CONF_AVAILABILITY_ENTITY_ID, entry.data.get(CONF_AVAILABILITY_ENTITY_ID)
    )
    availability_topic = entry.options.get(
        CONF_AVAILABILITY_TOPIC, entry.data.get(CONF_AVAILABILITY_TOPIC)
    )
    boot_delay = float(
        entry.options.get(
            CONF_BOOT_DELAY,
            entry.data.get(CONF_BOOT_DELAY, DEFAULT_BOOT_DELAY),
        )
    )

    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service(
        "speed_adjust",
        {},
        "async_speed_adjust",
    )
    platform.async_register_entity_service(
        "set_timer",
        {vol.Required("duration"): vol.All(vol.Coerce(int), vol.Range(min=1, max=8))},
        "async_set_timer",
    )

    async_add_entities([
        SuperfanEntity(
            entry=entry,
            fan_model=fan_model,
            ir_format=ir_format,
            emitter_id=emitter_id,
            receiver_id=receiver_id,
            power_switch=power_switch,
            availability_entity_id=availability_id,
            availability_topic=availability_topic,
            boot_delay=boot_delay,
        )
    ])


class SuperfanEntity(FanEntity, RestoreEntity):
    """Representation of a Superfan or Multi-Brand Indian BLDC Fan."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_supported_features = (
        FanEntityFeature.SET_SPEED
        | FanEntityFeature.PRESET_MODE
        | FanEntityFeature.TURN_OFF
        | FanEntityFeature.TURN_ON
    )

    def __init__(
        self,
        entry: ConfigEntry,
        fan_model: str,
        emitter_id: str,
        ir_format: str = IR_FORMAT_AUTO,
        receiver_id: str | None = None,
        power_switch: str | None = None,
        backend: str | None = None,
        boot_delay: float = DEFAULT_BOOT_DELAY,
        availability_entity_id: str | None = None,
        availability_topic: str | None = None,
    ) -> None:
        """Initialize the fan."""
        self._entry = entry
        self._model = fan_model
        self._ir_format = ir_format
        self._emitter_id = emitter_id
        self._receiver_id = receiver_id
        self._power_switch = power_switch
        self._availability_entity_id = (
            availability_entity_id
            or (
                entry.options.get(
                    CONF_AVAILABILITY_ENTITY_ID,
                    entry.data.get(CONF_AVAILABILITY_ENTITY_ID) if hasattr(entry, "data") else None,
                )
                if hasattr(entry, "options")
                else (entry.data.get(CONF_AVAILABILITY_ENTITY_ID) if hasattr(entry, "data") else None)
            )
        )
        self._availability_topic = (
            availability_topic
            or (
                entry.options.get(
                    CONF_AVAILABILITY_TOPIC,
                    entry.data.get(CONF_AVAILABILITY_TOPIC) if hasattr(entry, "data") else None,
                )
                if hasattr(entry, "options")
                else (entry.data.get(CONF_AVAILABILITY_TOPIC) if hasattr(entry, "data") else None)
            )
        )
        self._boot_delay = boot_delay
        self._ir_blaster_available_override: bool | None = None
        self._previous_available: bool = True

        self._attr_unique_id = f"{entry.entry_id}_fan"
        self._attr_name = None

        # Determine speed count, presets based on model
        if self._model == MODEL_ATOMBERG:
            self._attr_speed_count = 6
            self._attr_preset_modes = ATOMBERG_PRESET_MODES
            default_pct = 50
        elif self._model == MODEL_T10:
            self._attr_speed_count = 5
            self._attr_preset_modes = SUPERFAN_T10_PRESET_MODES
            default_pct = 60
        else:
            self._attr_speed_count = 3
            self._attr_preset_modes = SUPERFAN_T12_6_PRESET_MODES
            default_pct = 66

        self._default_pct: int = default_pct
        self._switch_turned_on_time: float = 0.0
        self._target_power_switch_state: str | None = None
        self._last_command_time: float = 0.0
        self._last_sent_cmd_byte: int | None = None
        self._last_sent_time: float = 0.0
        self._last_command_source: str = "Init"
        self._last_requested_action: str | None = None
        self._is_esphome: bool = False

        self._attr_is_on: bool = False
        self._attr_percentage: int | None = 0
        self._attr_preset_mode: str | None = None
        self._last_percentage: int = default_pct
        self._last_preset_mode: str | None = None
        self._attr_assumed_state: bool = True

        self._attr_device_info = {
            "identifiers": {(DOMAIN, entry.entry_id)},
            "name": entry.title or "Fan",
            "manufacturer": get_manufacturer(self._model),
            "model": self._model,
        }

    @property
    def available(self) -> bool:
        """Return True if fan entity is available.

        Since Superfan IR is an IR-controlled fan, it requires an available
        IR blaster emitter. If a power switch is configured, that power switch
        must also not be unavailable.
        """
        entry_data = self.hass.data.get(DOMAIN, {}).get(self._entry.entry_id) if hasattr(self, "hass") and self.hass else None
        blaster_override = entry_data.ir_blaster_available_override if entry_data else (self._ir_blaster_available_override is not False)
        if not emitter_available(
            self.hass if hasattr(self, "hass") else None,
            self._emitter_id,
            self._availability_entity_id,
            blaster_override=blaster_override,
        ):
            return False
        if self._power_switch and hasattr(self, "hass") and self.hass:
            st = self.hass.states.get(self._power_switch)
            if st is not None and str(st.state).lower() in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                return False
        return True

    async def async_added_to_hass(self) -> None:
        """Restore state and register event listeners."""
        await super().async_added_to_hass()
        if hasattr(self, "hass") and self.hass:
            entry_data = self.hass.data.get(DOMAIN, {}).get(self._entry.entry_id)
            if entry_data and hasattr(entry_data, "add_listener"):
                self.async_on_remove(entry_data.add_listener(self._async_entry_data_changed))

        last_state = await self.async_get_last_state()
        if last_state:
            self._attr_is_on = last_state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN, "off")
            if self._attr_is_on:
                self._attr_percentage = last_state.attributes.get("percentage", self._last_percentage)
                self._attr_preset_mode = last_state.attributes.get("preset_mode")
                if self._attr_percentage and self._attr_percentage > 0:
                    self._last_percentage = self._attr_percentage
                if self._attr_preset_mode:
                    self._last_preset_mode = self._attr_preset_mode
            else:
                self._attr_percentage = 0
                self._attr_preset_mode = None

        if self._emitter_id:
            if is_mqtt_topic(self._emitter_id):
                try:
                    from homeassistant.components.mqtt.const import MQTT_CONNECTION_STATE
                except ImportError:
                    MQTT_CONNECTION_STATE = "mqtt_connection_state"
                from homeassistant.helpers.dispatcher import async_dispatcher_connect

                self.async_on_remove(
                    async_dispatcher_connect(
                        self.hass,
                        MQTT_CONNECTION_STATE,
                        self._async_mqtt_connection_changed,
                    )
                )
            else:
                from homeassistant.helpers import entity_registry as er

                ent_reg = er.async_get(self.hass)
                entry = ent_reg.async_get(self._emitter_id)
                self._is_esphome = (
                    (entry is not None and entry.platform == "esphome")
                    or self._emitter_id.startswith("infrared.")
                    or self._emitter_id.startswith("esphome.")
                )

                self.async_on_remove(
                    async_track_state_change_event(
                        self.hass, [self._emitter_id], self._async_emitter_state_changed
                    )
                )

        if self._power_switch:
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass, [self._power_switch], self._async_switch_state_changed
                )
            )

        self._receiver_subscribed = False
        if self._receiver_id:
            if self._receiver_id.startswith("infrared."):
                self._try_subscribe_ir_receiver()
                if not self._receiver_subscribed:
                    self.async_on_remove(
                        async_track_state_change_event(
                            self.hass,
                            [self._receiver_id],
                            self._async_receiver_availability_changed,
                        )
                    )
            else:
                _LOGGER.debug(
                    "IR receiver %s is not an infrared entity; skipping live signal subscription",
                    self._receiver_id,
                )

        if self._availability_entity_id:
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass, [self._availability_entity_id], self._async_availability_state_changed
                )
            )

    @callback
    def _async_switch_state_changed(self, event: Event) -> None:
        """Handle power switch state updates."""
        new_state = event.data.get("new_state")
        if new_state is None or new_state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return

        if self._target_power_switch_state == new_state.state:
            self._target_power_switch_state = None

        self._notify_control_source("Mains Switch")
        self._last_command_source = "Mains Switch"
        self._last_command_time = time.monotonic()
        self._last_requested_action = None

        if new_state.state == "off":
            self._attr_is_on = False
            self._attr_percentage = 0
            self._attr_preset_mode = None
        elif new_state.state == "on" and not self._attr_is_on:
            self._switch_turned_on_time = time.monotonic()
            self._attr_is_on = True
            if self._last_preset_mode and self._last_preset_mode in self._attr_preset_modes:
                self._attr_preset_mode = self._last_preset_mode
                self._attr_percentage = None
            else:
                self._attr_percentage = (
                    self._last_percentage if self._last_percentage > 0 else self._default_pct
                )
                self._attr_preset_mode = None

        self.async_write_ha_state()

    def _try_subscribe_ir_receiver(self) -> bool:
        """Attempt to subscribe to the configured native infrared receiver."""
        if not self._receiver_id or self._receiver_subscribed:
            return self._receiver_subscribed
        try:
            from homeassistant.components.infrared import async_subscribe_receiver

            self.async_on_remove(
                async_subscribe_receiver(
                    self.hass,
                    self._receiver_id,
                    self._async_ir_receiver_signal,
                )
            )
            self._receiver_subscribed = True
            return True
        except (ImportError, AttributeError, HomeAssistantError) as err:
            if isinstance(err, HomeAssistantError) and not getattr(self.hass, "is_running", True):
                _LOGGER.debug(
                    "Infrared receiver %s not ready during startup yet; will retry when available: %s",
                    self._receiver_id,
                    err,
                )
            else:
                _LOGGER.warning(
                    "Could not subscribe to infrared receiver %s yet: %s",
                    self._receiver_id,
                    err,
                )
            return False

    @callback
    def _async_receiver_availability_changed(self, event: Event) -> None:
        """Retry subscribing once the infrared receiver entity becomes available."""
        if self._receiver_subscribed:
            return
        new_state = event.data.get("new_state")
        if new_state is None or new_state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return
        self._try_subscribe_ir_receiver()

    @callback
    def _async_ir_receiver_signal(self, command: Any) -> bool:
        """Decode incoming raw IR command from infrared.async_subscribe_receiver."""
        timings = None
        if hasattr(command, "get_raw_timings"):
            timings = command.get_raw_timings()
        elif hasattr(command, "raw_timings"):
            timings = command.raw_timings
        elif hasattr(command, "timings"):
            timings = command.timings
        elif isinstance(command, (list, tuple)):
            timings = list(command)

        if not timings:
            return False

        decoded = SuperfanNEC.decode_raw_timings(list(timings))
        if not decoded:
            return False

        addr, cmd = decoded
        return self._apply_decoded_nec(addr, cmd)

    @callback
    def _apply_decoded_nec(self, addr: int, cmd: int) -> bool:
        """Apply a decoded NEC (address, command) pair to entity state."""
        try:
            action = SuperfanNEC.decode_nec(addr, cmd, model=self._model)
            if not action:
                return False

            if (
                self._last_sent_cmd_byte == cmd
                and (time.monotonic() - self._last_sent_time) < 1.0
            ):
                _LOGGER.debug(
                    "Ignoring echoed IR signal for %s (cmd=0x%02X within 1.0s of transmit)",
                    self._model,
                    cmd,
                )
                return False

            _LOGGER.debug("Physical IR remote pressed for %s: %s", self._model, action)
            self._notify_control_source("IR Remote")
            self._last_command_source = "IR Remote"
            self._last_command_time = time.monotonic()
            self._last_requested_action = None

            if action == "Power":
                self._attr_is_on = not self._attr_is_on
                if self._attr_is_on:
                    self._attr_percentage = self._last_percentage
                else:
                    self._attr_percentage = 0
                    self._attr_preset_mode = None
            elif action == "Power On":
                self._attr_is_on = True
                self._attr_percentage = self._last_percentage
            elif action == "Power Off":
                self._attr_is_on = False
                self._attr_percentage = 0
                self._attr_preset_mode = None
            elif action in ("Low", "Medium", "High", "1", "2", "3", "4", "5", "6", "Boost"):
                self._attr_is_on = True
                pct = self._map_speed_to_percentage(action)
                self._attr_percentage = pct
                self._last_percentage = pct
                self._attr_preset_mode = None
                self._last_preset_mode = None
            elif action in self._attr_preset_modes:
                if action in RESUMABLE_PRESET_MODES:
                    self._attr_is_on = True
                    self._attr_preset_mode = action
                    self._last_preset_mode = action
                    self._attr_percentage = None

            self.async_write_ha_state()
            return True
        except Exception as err:
            _LOGGER.debug("Error processing IR receiver signal (addr=0x%04X, cmd=0x%02X): %s", addr, cmd, err)
            return False

    async def _async_trigger_reconnect_resync(self) -> None:
        """Resync pending state to blaster upon reconnection."""
        fan_name = self.name or (self._entry.title if hasattr(self, "_entry") and self._entry else "Fan")
        elapsed = time.monotonic() - self._last_command_time
        if (
            self._last_command_source == "HA"
            and self._last_requested_action is not None
            and self._last_requested_action not in NON_RESYNCABLE_ACTIONS
            and elapsed <= 180.0
        ):
            _LOGGER.info(
                "IR blaster %s reconnected after %.1fs — resyncing '%s' for %s",
                self._emitter_id,
                elapsed,
                self._last_requested_action,
                fan_name,
            )
            if self._is_esphome:
                await asyncio.sleep(0.3)
            action_to_send = self._last_requested_action
            self._last_requested_action = None
            self._last_command_source = "Blaster Reconnect Resync"
            # INVARIANT: Must call the low-level transport primitive `_send_ir_command` directly.
            # Do NOT route through public methods (async_turn_on, async_set_percentage, etc.)
            # as those re-stamp _last_command_time and _last_requested_action, which would allow
            # a flapping connection to recursively re-arm resync indefinitely.
            await self._send_ir_command(action_to_send)
        else:
            _LOGGER.debug(
                "IR blaster %s reconnected — resync skipped (source=%s, elapsed=%.1fs, pending=%s)",
                self._emitter_id,
                self._last_command_source,
                elapsed,
                self._last_requested_action,
            )

    async def _async_emitter_state_changed(self, event: Event) -> None:
        """Handle IR blaster emitter availability changes."""
        old_state = event.data.get("old_state")
        new_state = event.data.get("new_state")
        self._ir_blaster_available_override = None
        entry_data = self.hass.data.get(DOMAIN, {}).get(self._entry.entry_id) if hasattr(self, "hass") and self.hass else None
        if entry_data and hasattr(entry_data, "set_blaster_override"):
            entry_data.set_blaster_override(True)
        try:
            self.async_write_ha_state()
        except Exception:
            pass

        if new_state is None or new_state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return

        # Trigger only on the edge transition from unavailable/unknown to available
        if old_state is not None and old_state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return

        # Check availability sensor boundary if configured
        if self._availability_entity_id and hasattr(self, "hass") and self.hass:
            st = self.hass.states.get(self._availability_entity_id)
            if st is not None and not is_blaster_available_by_sensor(st.state, self._availability_entity_id):
                return

        await self._async_trigger_reconnect_resync()

    async def _async_availability_state_changed(self, event: Event) -> None:
        """Handle availability entity state changes."""
        old_state = event.data.get("old_state")
        new_state = event.data.get("new_state")
        old_raw = getattr(old_state, "state", None) if old_state else None
        new_raw = getattr(new_state, "state", None) if new_state else None
        was_avail = is_blaster_available_by_sensor(old_raw, self._availability_entity_id) if old_raw else False
        is_avail = is_blaster_available_by_sensor(new_raw, self._availability_entity_id) if new_raw else False

        self._ir_blaster_available_override = None
        entry_data = self.hass.data.get(DOMAIN, {}).get(self._entry.entry_id) if hasattr(self, "hass") and self.hass else None
        if entry_data and hasattr(entry_data, "set_blaster_override"):
            entry_data.set_blaster_override(True)
        try:
            self.async_write_ha_state()
        except Exception:
            pass

        if is_avail and not was_avail:
            # If emitter entity is also configured, ensure it is available in HA
            if self._emitter_id and hasattr(self, "hass") and self.hass:
                st = self.hass.states.get(self._emitter_id)
                if st is not None and str(st.state).lower() in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                    return
            await self._async_trigger_reconnect_resync()

    @callback
    def _async_mqtt_connection_changed(self, status: bool | None = None) -> None:
        """Handle MQTT broker connection state updates."""
        self._ir_blaster_available_override = None
        entry_data = (
            self.hass.data.get(DOMAIN, {}).get(self._entry.entry_id)
            if hasattr(self, "hass") and self.hass
            else None
        )
        if entry_data and hasattr(entry_data, "set_blaster_override"):
            entry_data.set_blaster_override(True)
        try:
            self.async_write_ha_state()
        except Exception:
            pass

        if status is True:
            # Check availability sensor boundary if configured
            if self._availability_entity_id and hasattr(self, "hass") and self.hass:
                st = self.hass.states.get(self._availability_entity_id)
                if st is not None and not is_blaster_available_by_sensor(st.state, self._availability_entity_id):
                    return
            self.hass.async_create_task(self._async_trigger_reconnect_resync())

    @callback
    def _async_entry_data_changed(self) -> None:
        """Handle entry data updates (such as blaster availability override)."""
        was_avail = self._previous_available
        self.async_write_ha_state()
        now_avail = self.available
        self._previous_available = now_avail
        if not was_avail and now_avail:
            self.hass.async_create_task(self._async_trigger_reconnect_resync())

    def _map_speed_to_percentage(self, speed_key: str) -> int:
        if self._model == MODEL_ATOMBERG:
            return SPEED_MAP_6.get(speed_key, 50)
        if self._model == MODEL_T10:
            return SPEED_MAP_5.get(speed_key, 60)
        return SPEED_MAP_3.get(speed_key, 66)

    def _map_percentage_to_speed(self, percentage: int) -> str:
        """Map percentage to discrete model-specific speed key."""
        if self._model == MODEL_ATOMBERG:
            if percentage <= 17:
                return "1"
            if percentage <= 34:
                return "2"
            if percentage <= 50:
                return "3"
            if percentage <= 67:
                return "4"
            if percentage <= 84:
                return "5"
            return "Boost"
        if self._model == MODEL_T10:
            if percentage <= 20:
                return "1"
            if percentage <= 40:
                return "2"
            if percentage <= 60:
                return "3"
            if percentage <= 80:
                return "4"
            return "5"
        if percentage <= 33:
            return "Low"
        if percentage <= 66:
            return "Medium"
        return "High"

    async def _ensure_power(self) -> None:
        """Ensure the power switch is turned on and fan MCU is boot-ready before sending an IR command."""
        if not self._power_switch:
            return

        switch_state = self.hass.states.get(self._power_switch)
        # If switch was targeted to turn off or is not currently ON
        if self._target_power_switch_state == "off" or switch_state is None or switch_state.state != "on":
            self._target_power_switch_state = "on"
            await self.hass.services.async_call(
                "switch",
                "turn_on",
                {"entity_id": self._power_switch},
                context=self._context,
            )
            self._switch_turned_on_time = time.monotonic()
            await asyncio.sleep(self._boot_delay)
            return

        # Switch is confirmed ON; wait for MCU boot grace period if recently turned on
        elapsed = time.monotonic() - self._switch_turned_on_time
        if elapsed < self._boot_delay:
            await asyncio.sleep(max(0.1, self._boot_delay - elapsed))

    def _notify_control_source(self, source: str) -> None:
        """Update shared last controlled via sensor."""
        entry_data = self.hass.data.get(DOMAIN, {}).get(self._entry.entry_id)
        if entry_data and hasattr(entry_data, "set_last_controlled_via"):
            entry_data.set_last_controlled_via(source)

    async def _send_ir_command(self, code_key: str) -> bool:
        """Send IR command using the configured format and transport backend.

        INVARIANT: This method is a pure low-level transport primitive with NO
        state-tracking side effects. The resync-on-reconnect handler depends on
        this purity to transmit recovery frames without re-arming pending intents.
        """
        emitter = self._emitter_id
        if not emitter:
            _LOGGER.error("No emitter entity configured for %s", self.name)
            return False

        if self._availability_entity_id and hasattr(self, "hass") and self.hass:
            st = self.hass.states.get(self._availability_entity_id)
            if st is not None and not is_blaster_available_by_sensor(st, self._availability_entity_id):
                _LOGGER.warning(
                    "[Superfan IR] Command '%s' blocked: IR transmitter %s is unavailable per %s",
                    code_key,
                    emitter,
                    self._availability_entity_id,
                )
                raise HomeAssistantError(
                    f"IR transmitter {emitter} is unavailable per {self._availability_entity_id}"
                )

        self._notify_control_source("IR Blaster")
        try:
            fmt = self._ir_format
            addr = SuperfanNEC.get_address(self._model)
            cmd_byte = SuperfanNEC.get_command_byte(code_key, self._model)
            self._last_sent_cmd_byte = cmd_byte
            self._last_sent_time = time.monotonic()
            _LOGGER.info(
                "[Superfan IR] Dispatching '%s' for model '%s' (Addr=0x%04X, Cmd=0x%02X) via %s (Format=%s)",
                code_key,
                self._model,
                addr,
                cmd_byte,
                emitter,
                fmt,
            )

            if fmt == IR_FORMAT_AUTO:
                from homeassistant.helpers import entity_registry as er

                try:
                    ent_reg = er.async_get(self.hass)
                    ent_entry = ent_reg.async_get(emitter) if ent_reg else None
                    platform = (
                        ent_entry.platform
                        if (ent_entry and isinstance(getattr(ent_entry, "platform", None), str))
                        else None
                    )
                except Exception:
                    platform = None

                if platform == "broadlink":
                    fmt = IR_FORMAT_BROADLINK
                elif platform == "tuya":
                    fmt = IR_FORMAT_TUYA
                elif platform == "tasmota":
                    fmt = IR_FORMAT_TASMOTA
                elif platform in ("esphome", "infrared") or emitter.startswith("infrared."):
                    fmt = IR_FORMAT_RAW
                else:
                    emitter_lower = emitter.lower()
                    if "broadlink" in emitter_lower:
                        fmt = IR_FORMAT_BROADLINK
                    elif emitter.startswith("remote."):
                        fmt = IR_FORMAT_TUYA
                    else:
                        fmt = IR_FORMAT_RAW

            if fmt == IR_FORMAT_BROADLINK:
                payload = SuperfanNEC.get_broadlink_base64(code_key, self._model)
                await self.hass.services.async_call(
                    "remote",
                    "send_command",
                    {
                        "entity_id": emitter,
                        "command": [f"b64:{payload}" if not payload.startswith("b64:") else payload],
                        "num_repeats": 1,
                        "delay_secs": 0.1,
                    },
                    blocking=True,
                    context=self._context,
                )
            elif fmt == IR_FORMAT_TUYA:
                payload = SuperfanNEC.get_tuya_base64(code_key, self._model)
                await self.hass.services.async_call(
                    "remote",
                    "send_command",
                    {
                        "entity_id": emitter,
                        "command": [payload],
                        "num_repeats": 1,
                        "delay_secs": 0.1,
                    },
                    blocking=True,
                    context=self._context,
                )
            elif fmt == IR_FORMAT_PRONTO:
                pronto_payload = SuperfanNEC.get_pronto_hex(code_key, self._model)
                await self.hass.services.async_call(
                    "remote",
                    "send_command",
                    {
                        "entity_id": emitter,
                        "command": [pronto_payload],
                        "num_repeats": 1,
                        "delay_secs": 0.1,
                    },
                    blocking=True,
                    context=self._context,
                )
            elif fmt == IR_FORMAT_TASMOTA:
                tasmota_payload = SuperfanNEC.get_tasmota_payload(code_key, self._model)
                payload_json = json.dumps(tasmota_payload)
                if is_mqtt_topic(emitter):
                    if not self.hass.services.has_service("mqtt", "publish"):
                        raise HomeAssistantError("MQTT service 'mqtt.publish' is not available")
                    _LOGGER.info(
                        "[Superfan IR] Transmitting Tasmota IR via mqtt.publish -> %s: %s",
                        emitter,
                        payload_json,
                    )
                    try:
                        await self.hass.services.async_call(
                            "mqtt",
                            "publish",
                            {
                                "topic": emitter,
                                "payload": payload_json,
                            },
                            blocking=True,
                            context=self._context,
                        )
                    except Exception as err:
                        _LOGGER.error("Failed to publish Tasmota IR command to %s: %s", emitter, err)
                        raise HomeAssistantError(f"Failed to publish MQTT IR command to {emitter}: {err}") from err
                else:
                    _LOGGER.info(
                        "[Superfan IR] Transmitting Tasmota IR via remote.send_command -> %s: %s",
                        emitter,
                        tasmota_payload["Data"],
                    )
                    await self.hass.services.async_call(
                        "remote",
                        "send_command",
                        {
                            "entity_id": emitter,
                            "command": [tasmota_payload["Data"]],
                        },
                        blocking=True,
                        context=self._context,
                    )
            else:
                from .utils import RawIRCommand
                from homeassistant.components.infrared.helpers import async_send_command

                raw_timings = SuperfanNEC.get_raw_timings(code_key, self._model)
                command = RawIRCommand(raw_timings)
                if is_esphome_2026_10_or_newer(self.hass, emitter):
                    _LOGGER.info(
                        "Transmitting native IR via ESPHome 2026.10+ blaster %s with 2.5s completion timeout",
                        emitter,
                    )
                    try:
                        await asyncio.wait_for(
                            async_send_command(self.hass, emitter, command),
                            timeout=2.5,
                        )
                    except asyncio.TimeoutError:
                        _LOGGER.warning(
                            "ESPHome 2026.10+ IR blaster %s timed out after 2.5s waiting for transmit completion",
                            emitter,
                        )
                        entry_data = self.hass.data.get(DOMAIN, {}).get(self._entry.entry_id) if hasattr(self, "hass") and self.hass else None
                        if entry_data and hasattr(entry_data, "set_blaster_override"):
                            entry_data.set_blaster_override(False)
                        self._ir_blaster_available_override = False
                        self.async_write_ha_state()
                        raise HomeAssistantError(
                            f"ESPHome 2026.10+ IR blaster {emitter} timed out after 2.5s waiting for transmit completion"
                        )
                    except Exception as err:
                        _LOGGER.warning(
                            "ESPHome 2026.10+ IR blaster %s transmit failed: %s",
                            emitter,
                            err,
                        )
                        entry_data = self.hass.data.get(DOMAIN, {}).get(self._entry.entry_id) if hasattr(self, "hass") and self.hass else None
                        if entry_data and hasattr(entry_data, "set_blaster_override"):
                            entry_data.set_blaster_override(False)
                        self._ir_blaster_available_override = False
                        self.async_write_ha_state()
                        raise HomeAssistantError(
                            f"ESPHome 2026.10+ IR blaster {emitter} transmit failed: {err}"
                        )
                else:
                    await async_send_command(self.hass, emitter, command)

            entry_data = self.hass.data.get(DOMAIN, {}).get(self._entry.entry_id) if hasattr(self, "hass") and self.hass else None
            if entry_data and hasattr(entry_data, "set_blaster_override"):
                entry_data.set_blaster_override(True)
            self._ir_blaster_available_override = True
            return True
        except HomeAssistantError:
            raise
        except Exception as err:
            _LOGGER.error("Failed to dispatch IR command (%s) for %s: %s", code_key, self._model, err)
            return False

    async def async_turn_on(
        self,
        percentage: int | None = None,
        preset_mode: str | None = None,
        **kwargs: Any,
    ) -> None:
        """Turn on the fan."""
        await self._ensure_power()

        if percentage is None and preset_mode is None:
            if (
                self._last_preset_mode
                and self._last_preset_mode in RESUMABLE_PRESET_MODES
                and self._last_preset_mode in self._attr_preset_modes
            ):
                target_preset = self._last_preset_mode
                self._last_command_source = "HA"
                self._last_command_time = time.monotonic()
                if target_preset not in NON_RESYNCABLE_ACTIONS:
                    self._last_requested_action = target_preset
                else:
                    self._last_requested_action = None
                if not await self._send_ir_command(target_preset):
                    return
                self._attr_is_on = True
                self._attr_preset_mode = target_preset
                self._attr_percentage = None
            else:
                target_pct = (
                    self._last_percentage if self._last_percentage > 0 else self._default_pct
                )
                speed_key = self._map_percentage_to_speed(target_pct)
                self._last_command_source = "HA"
                self._last_command_time = time.monotonic()
                self._last_requested_action = speed_key
                if not await self._send_ir_command(speed_key):
                    return
                self._attr_is_on = True
                self._attr_percentage = target_pct
                self._attr_preset_mode = None
        elif percentage is not None:
            await self.async_set_percentage(percentage)
            return
        elif preset_mode is not None:
            await self.async_set_preset_mode(preset_mode)
            return

        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off the fan."""
        self._last_command_source = "HA"
        self._last_command_time = time.monotonic()

        if self._power_switch:
            self._last_requested_action = None
            self._target_power_switch_state = "off"
            try:
                await self.hass.services.async_call(
                    "switch",
                    "turn_off",
                    {"entity_id": self._power_switch},
                    context=self._context,
                )
            except Exception as err:
                _LOGGER.error("Failed to turn off power switch %s: %s", self._power_switch, err)
                return
        else:
            if not self._attr_is_on:
                _LOGGER.debug("Fan is already off; skipping Power toggle IR command")
                return
            cmd = "Power"
            if cmd not in NON_RESYNCABLE_ACTIONS:
                self._last_requested_action = cmd
            else:
                self._last_requested_action = None
            if not await self._send_ir_command(cmd):
                return

        self._attr_is_on = False
        self._attr_percentage = 0
        self._attr_preset_mode = None
        self.async_write_ha_state()

    async def async_set_percentage(self, percentage: int) -> None:
        """Set the speed of the fan."""
        if percentage == 0:
            await self.async_turn_off()
            return

        await self._ensure_power()
        key = self._map_percentage_to_speed(percentage)
        self._last_command_source = "HA"
        self._last_command_time = time.monotonic()
        self._last_requested_action = key

        if not await self._send_ir_command(key):
            return

        self._attr_is_on = True
        self._attr_percentage = percentage
        self._last_percentage = percentage
        self._attr_preset_mode = None
        self._last_preset_mode = None
        self.async_write_ha_state()

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Set new preset mode."""
        if preset_mode not in self._attr_preset_modes:
            return

        await self._ensure_power()
        self._last_command_source = "HA"
        self._last_command_time = time.monotonic()
        if preset_mode not in NON_RESYNCABLE_ACTIONS:
            self._last_requested_action = preset_mode
        else:
            self._last_requested_action = None

        if not await self._send_ir_command(preset_mode):
            return

        if preset_mode in RESUMABLE_PRESET_MODES:
            self._attr_is_on = True
            self._attr_preset_mode = preset_mode
            self._last_preset_mode = preset_mode
            self._attr_percentage = None
        self.async_write_ha_state()

    async def async_speed_adjust(self) -> None:
        """Cycle through the model's discrete speed steps."""
        await self._ensure_power()
        if self._model == MODEL_ATOMBERG:
            steps = [16, 33, 50, 66, 83, 100]
        elif self._model == MODEL_T10:
            steps = [20, 40, 60, 80, 100]
        else:
            steps = [33, 66, 100]

        current_pct = self._attr_percentage or self._last_percentage
        idx = min(range(len(steps)), key=lambda i: abs(steps[i] - current_pct))
        next_pct = steps[(idx + 1) % len(steps)]
        await self.async_set_percentage(next_pct)

    async def async_set_timer(self, duration: int) -> None:
        """Set a hardware-level sleep timer for models with duration codes."""
        if self._model == MODEL_ATOMBERG:
            raise ServiceValidationError(
                "Atomberg remotes only support a single timer toggle preset and do not accept durations"
            )
        if duration not in (2, 6):
            raise ServiceValidationError(
                f"Unsupported timer duration '{duration}' hours for {self._model}. Supported durations: 2, 6"
            )
        await self._ensure_power()
        key = "2hr Timer" if duration == 2 else "6hr Timer"
        await self._send_ir_command(key)
