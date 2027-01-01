import pytest
from unittest.mock import MagicMock, AsyncMock, patch
from homeassistant.components.fan import FanEntityFeature
from homeassistant.core import Event
from custom_components.superfan_ir.fan import SuperfanEntity
from custom_components.superfan_ir.const import (
    MODEL_ATOMBERG,
    MODEL_T10,
    MODEL_T12_6,
    BACKEND_INFRARED,
    CONF_POWER_SWITCH,
    CONF_RECEIVER_ENTITY_ID,
)


@pytest.fixture
def mock_entry():
    entry = MagicMock()
    entry.entry_id = "superfan_entry_id"
    entry.title = "Master Bedroom Fan"
    entry.data = {
        "name": "Master Bedroom Fan",
        "fan_model": MODEL_T10,
        "backend": BACKEND_INFRARED,
        "emitter_entity_id": "infrared.living_blaster",
    }
    entry.options = {}
    return entry


@pytest.mark.asyncio
async def test_superfan_t10_state_memory_retention(mock_entry):
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T10,
        backend=BACKEND_INFRARED,
        emitter_id="infrared.living_blaster",
    )
    fan.entity_id = "fan.master_bedroom_fan"
    fan.hass = MagicMock()
    fan.hass.services.async_call = AsyncMock()

    # 1. Turn on and set percentage to 80% (Speed 4)
    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock), patch.object(fan, "async_write_ha_state"):
        await fan.async_set_percentage(80)
        assert fan.is_on is True
        assert fan.percentage == 80

    # 2. Turn off (percentage goes to 0, but _last_percentage stays 80)
    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock), patch.object(fan, "async_write_ha_state"):
        await fan.async_turn_off()
        assert fan.is_on is False
        assert fan.percentage == 0
        assert fan._last_percentage == 80

    # 3. Turn on without args (restores 80% speed code "4" instead of resetting to default)
    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock) as mock_send, patch.object(fan, "async_write_ha_state"):
        await fan.async_turn_on()
        assert fan.is_on is True
        assert fan.percentage == 80
        mock_send.assert_called_with("4")

    # 4. Turn on with active preset (restores preset mode IR command)
    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock) as mock_send, patch.object(fan, "async_write_ha_state"):
        await fan.async_set_preset_mode("Breeze Mode")
        await fan.async_turn_off()
        await fan.async_turn_on()
        assert fan.is_on is True
        assert fan.preset_mode == "Breeze Mode"
        mock_send.assert_called_with("Breeze Mode")


@pytest.mark.asyncio
async def test_atomberg_fan_speeds_and_presets(mock_entry):
    mock_entry.title = "Living Room Atomberg Fan"
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_ATOMBERG,
        backend=BACKEND_INFRARED,
        emitter_id="infrared.living_blaster",
    )
    fan.entity_id = "fan.living_room_atomberg_fan"
    fan.hass = MagicMock()
    fan.hass.services.async_call = AsyncMock()

    assert fan.speed_count == 6
    assert "Sleep Mode" in fan.preset_modes
    assert "LED Light" in fan.preset_modes

    # Set speed to 100% (Boost)
    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock) as mock_send, patch.object(fan, "async_write_ha_state"):
        await fan.async_set_percentage(100)
        assert fan.is_on is True
        assert fan.percentage == 100
        mock_send.assert_called_with("Boost")

    # Set preset to Sleep Mode
    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock) as mock_send, patch.object(fan, "async_write_ha_state"):
        await fan.async_set_preset_mode("Sleep Mode")
        assert fan.is_on is True
        assert fan.preset_mode == "Sleep Mode"
        mock_send.assert_called_with("Sleep Mode")


@pytest.mark.asyncio
async def test_smart_switch_power_interlock(mock_entry):
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T10,
        backend=BACKEND_INFRARED,
        emitter_id="infrared.living_blaster",
        power_switch="switch.fan_smart_plug",
    )
    fan.entity_id = "fan.master_bedroom_fan"
    fan.hass = MagicMock()
    fan.hass.services.async_call = AsyncMock()

    switch_state = MagicMock()
    switch_state.state = "off"
    fan.hass.states.get.return_value = switch_state

    # Turning on should turn on smart switch, sleep 1.5s boot delay, and send restored speed IR (3 for default 60%)
    with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep, patch.object(fan, "_send_ir_command", new_callable=AsyncMock) as mock_send, patch.object(fan, "async_write_ha_state"):
        await fan.async_turn_on()
        fan.hass.services.async_call.assert_called_with(
            "switch", "turn_on", {"entity_id": "switch.fan_smart_plug"}, context=fan._context
        )
        mock_sleep.assert_called_with(1.5)
        mock_send.assert_called_with("3")

    # Turning off should turn off smart switch directly
    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock) as mock_send, patch.object(fan, "async_write_ha_state"):
        await fan.async_turn_off()
        fan.hass.services.async_call.assert_called_with(
            "switch", "turn_off", {"entity_id": "switch.fan_smart_plug"}, context=fan._context
        )
        # Power IR should NOT be sent when power switch is present
        mock_send.assert_not_called()


@pytest.mark.asyncio
async def test_physical_remote_ir_receiver_sync_atomberg(mock_entry):
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_ATOMBERG,
        backend=BACKEND_INFRARED,
        emitter_id="infrared.living_blaster",
        receiver_id="sensor.esphome_ir_receiver",
    )
    fan.entity_id = "fan.living_room_atomberg_fan"
    fan.hass = MagicMock()
    fan.hass.services.async_call = AsyncMock()

    # Physical remote: Speed 3 (0xF300758A)
    event_data = {
        "new_state": MagicMock(state="0xF300758A")
    }
    event = Event("state_changed", data=event_data)

    with patch.object(fan, "async_write_ha_state") as mock_write:
        await fan._async_receiver_event(event)
        assert fan.is_on is True
        assert fan.percentage == 50  # Speed 3 for Atomberg
        mock_write.assert_called()

    # Physical remote: Boost button (0xF300708F)
    event_boost = Event("state_changed", data={"new_state": MagicMock(state="0xF300708F")})
    with patch.object(fan, "async_write_ha_state") as mock_write:
        await fan._async_receiver_event(event_boost)
        assert fan.is_on is True
        assert fan.percentage == 100  # Boost
        mock_write.assert_called()

    # Physical remote: Power toggle (0xF3006E91)
    event_power = Event("state_changed", data={"new_state": MagicMock(state="0xF3006E91")})
    with patch.object(fan, "async_write_ha_state") as mock_write:
        await fan._async_receiver_event(event_power)
        assert fan.is_on is False
        assert fan.percentage == 0
        mock_write.assert_called()


@pytest.mark.asyncio
async def test_send_ir_command_auto_detect_tuya(mock_entry):
    """Test that generic remote.* entities auto-detect to IR_FORMAT_TUYA."""
    from custom_components.superfan_ir.const import IR_FORMAT_AUTO
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T10,
        emitter_id="remote.tuya_ir_blaster",
        ir_format=IR_FORMAT_AUTO,
    )
    fan.entity_id = "fan.test_fan"
    fan.hass = MagicMock()
    fan.hass.services.async_call = AsyncMock()

    await fan._send_ir_command("1")
    fan.hass.services.async_call.assert_called_once()
    domain, service, service_data = fan.hass.services.async_call.call_args[0]
    assert domain == "remote"
    assert service == "send_command"
    assert service_data["entity_id"] == "remote.tuya_ir_blaster"
    from custom_components.superfan_ir.ir import SuperfanNEC
    assert service_data["command"][0] == SuperfanNEC.get_tuya_base64("1", MODEL_T10)


@pytest.mark.asyncio
async def test_send_ir_command_auto_detect_broadlink(mock_entry):
    """Test that broadlink remote entities auto-detect to IR_FORMAT_BROADLINK."""
    from custom_components.superfan_ir.const import IR_FORMAT_AUTO
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T10,
        emitter_id="remote.broadlink_rm4_pro",
        ir_format=IR_FORMAT_AUTO,
    )
    fan.entity_id = "fan.test_fan"
    fan.hass = MagicMock()
    fan.hass.services.async_call = AsyncMock()

    await fan._send_ir_command("1")
    fan.hass.services.async_call.assert_called_once()
    domain, service, service_data = fan.hass.services.async_call.call_args[0]
    assert domain == "remote"
    assert service == "send_command"
    assert service_data["entity_id"] == "remote.broadlink_rm4_pro"
    assert service_data["command"][0].startswith("b64:")


@pytest.mark.asyncio
async def test_send_ir_command_pronto(mock_entry):
    """Test that IR_FORMAT_PRONTO dispatches universal CCF Pronto hex via remote.send_command."""
    from custom_components.superfan_ir.const import IR_FORMAT_PRONTO
    from custom_components.superfan_ir.ir import SuperfanNEC

    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_ATOMBERG,
        emitter_id="remote.itach_blaster",
        ir_format=IR_FORMAT_PRONTO,
    )
    fan.entity_id = "fan.test_atomberg"
    fan.hass = MagicMock()
    fan.hass.services.async_call = AsyncMock()

    await fan._send_ir_command("Power")
    fan.hass.services.async_call.assert_called_once()
    domain, service, service_data = fan.hass.services.async_call.call_args[0]
    assert domain == "remote"
    assert service == "send_command"
    assert service_data["entity_id"] == "remote.itach_blaster"
    expected_pronto = SuperfanNEC.get_pronto_hex("Power", MODEL_ATOMBERG)
    assert service_data["command"][0] == expected_pronto
    assert expected_pronto.startswith("0000 006D")



@pytest.mark.asyncio
async def test_send_ir_command_auto_detect_infrared(mock_entry):
    """Test that infrared emitters auto-detect to IR_FORMAT_RAW and dispatch via async_send_command."""
    import types
    import sys
    from custom_components.superfan_ir.const import IR_FORMAT_AUTO
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T10,
        emitter_id="infrared.bedroom_fan_emitter",
        ir_format=IR_FORMAT_AUTO,
    )
    fan.entity_id = "fan.test_fan"
    fan.hass = MagicMock()

    mock_send = AsyncMock()
    ir_helpers_mod = types.ModuleType("homeassistant.components.infrared.helpers")
    ir_helpers_mod.async_send_command = mock_send

    with patch.dict(sys.modules, {"homeassistant.components.infrared.helpers": ir_helpers_mod}):
        await fan._send_ir_command("1")
        mock_send.assert_called_once()
        hass, emitter, command = mock_send.call_args[0]
        assert emitter == "infrared.bedroom_fan_emitter"
        assert hasattr(command, "get_raw_timings")
        assert len(command.get_raw_timings()) > 0


@pytest.mark.asyncio
async def test_send_ir_command_missing_emitter_returns_false(mock_entry):
    """Test that missing or empty emitter_id returns False and does not crash or update state."""
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T10,
        emitter_id="",
    )
    fan.entity_id = "fan.test_fan"
    fan.hass = MagicMock()

    result = await fan._send_ir_command("1")
    assert result is False

    await fan.async_set_percentage(80)
    assert fan.is_on is False
    assert fan.percentage == 0


@pytest.mark.asyncio
async def test_send_ir_command_failure_returns_false_and_preserves_state(mock_entry):
    """Test that synchronous transport failure returns False without raising and preserves entity state."""
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T10,
        emitter_id="remote.tuya_ir_blaster",
    )
    fan.entity_id = "fan.test_fan"
    fan.hass = MagicMock()
    fan.hass.services.async_call = AsyncMock(side_effect=RuntimeError("Connection refused"))

    result = await fan._send_ir_command("1")
    assert result is False

    # Calling async_set_percentage when transport fails should return early without setting state to ON
    await fan.async_set_percentage(80)
    assert fan.is_on is False
    assert fan.percentage == 0


@pytest.mark.asyncio
async def test_guarded_resync_on_emitter_reconnect_success(mock_entry):
    """Test that commands issued within TTL auto-resync when emitter recovers from unavailable."""
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T12_6,
        emitter_id="infrared.living_blaster",
    )
    fan.entity_id = "fan.test_fan"
    fan.hass = MagicMock()
    fan._is_esphome = True

    # 1. User sets speed to 66% (Medium) via HA UI
    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock) as mock_send, patch.object(
        fan, "async_write_ha_state"
    ):
        mock_send.return_value = True
        await fan.async_set_percentage(66)
        assert fan._last_command_source == "HA"
        assert fan._last_requested_action == "Medium"
        assert fan.percentage == 66
        mock_send.assert_called_once_with("Medium")

    # 2. Emitter transitions from unavailable -> available within 10 seconds
    event = MagicMock(spec=Event)
    old_state = MagicMock(state="unavailable")
    new_state = MagicMock(state="2026-09-01T00:00:00+00:00")
    event.data = {"old_state": old_state, "new_state": new_state}

    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock) as mock_resync_send, patch(
        "asyncio.sleep", new_callable=AsyncMock
    ) as mock_sleep:
        mock_resync_send.return_value = True
        await fan._async_emitter_state_changed(event)

        mock_sleep.assert_called_once_with(0.3)
        mock_resync_send.assert_called_once_with("Medium")
        # Action is consumed
        assert fan._last_requested_action is None


@pytest.mark.asyncio
async def test_guarded_resync_stale_ttl_discarded(mock_entry):
    """Test that commands older than 180s TTL are discarded on reconnect (preventing 3am ghost turn-on)."""
    import time

    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T12_6,
        emitter_id="infrared.living_blaster",
    )
    fan.entity_id = "fan.test_fan"
    fan.hass = MagicMock()

    # Simulate command issued 200 seconds ago
    fan._last_command_source = "HA"
    fan._last_command_time = time.monotonic() - 200.0
    fan._last_requested_action = "High"

    event = MagicMock(spec=Event)
    old_state = MagicMock(state="unavailable")
    new_state = MagicMock(state="2026-09-01T00:00:00+00:00")
    event.data = {"old_state": old_state, "new_state": new_state}

    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock) as mock_send:
        await fan._async_emitter_state_changed(event)
        mock_send.assert_not_called()


@pytest.mark.asyncio
async def test_guarded_resync_physical_remote_precedence(mock_entry):
    """Test that a physical remote press overrides HA command and aborts resync."""
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T10,
        emitter_id="infrared.living_blaster",
        receiver_id="infrared.living_receiver",
    )
    fan.entity_id = "fan.test_fan"
    fan.hass = MagicMock()

    # 1. HA sets speed to 80% (Speed 4)
    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock), patch.object(
        fan, "async_write_ha_state"
    ):
        await fan.async_set_percentage(80)
        assert fan._last_requested_action == "4"

    # 2. Physical remote is pressed (decoded NEC: Addr=0x00DF, Cmd=0x94 -> Speed 1)
    remote_event = MagicMock(spec=Event)
    remote_event.data = {
        "new_state": MagicMock(state="0x00DF946B")  # NEC full frame for Speed 1
    }
    with patch.object(fan, "async_write_ha_state"):
        await fan._async_receiver_event(remote_event)
        assert fan._last_command_source == "IR Remote"
        assert fan._last_requested_action is None

    # 3. Emitter recovers from unavailable -> available
    reconnect_event = MagicMock(spec=Event)
    reconnect_event.data = {
        "old_state": MagicMock(state="unavailable"),
        "new_state": MagicMock(state="available"),
    }
    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock) as mock_send:
        await fan._async_emitter_state_changed(reconnect_event)
        mock_send.assert_not_called()


@pytest.mark.asyncio
async def test_guarded_resync_mains_switch_precedence(mock_entry):
    """Test that toggling wall power switch off clears pending action and aborts resync."""
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T10,
        emitter_id="infrared.living_blaster",
        power_switch="switch.fan_mains",
    )
    fan.entity_id = "fan.test_fan"
    fan.hass = MagicMock()
    fan.hass.services.async_call = AsyncMock()

    # 1. HA command issued
    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock), patch.object(
        fan, "async_write_ha_state"
    ):
        await fan.async_set_percentage(80)
        assert fan._last_requested_action == "4"

    # 2. Wall switch turned off
    switch_event = MagicMock(spec=Event)
    switch_event.data = {"new_state": MagicMock(state="off")}
    with patch.object(fan, "async_write_ha_state"):
        fan._async_switch_state_changed(switch_event)
        assert fan._last_command_source == "Mains Switch"
        assert fan._last_requested_action is None

    # 3. Emitter recovers
    reconnect_event = MagicMock(spec=Event)
    reconnect_event.data = {
        "old_state": MagicMock(state="unavailable"),
        "new_state": MagicMock(state="available"),
    }
    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock) as mock_send:
        await fan._async_emitter_state_changed(reconnect_event)
        mock_send.assert_not_called()


@pytest.mark.asyncio
async def test_guarded_resync_decoupled_topology(mock_entry):
    """Test independent transmitter and receiver on separate devices."""
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T10,
        emitter_id="infrared.transmitter_device",
        receiver_id="infrared.receiver_device_separate",
    )
    fan.entity_id = "fan.test_fan"
    fan.hass = MagicMock()

    # Separate receiver receives command while transmitter is offline
    remote_event = MagicMock(spec=Event)
    remote_event.data = {"new_state": MagicMock(state="0x00DF9867")}  # Power toggle
    with patch.object(fan, "async_write_ha_state"):
        await fan._async_receiver_event(remote_event)
        assert fan._last_command_source == "IR Remote"
        assert fan._last_requested_action is None

    # Transmitter comes online
    reconnect_event = MagicMock(spec=Event)
    reconnect_event.data = {
        "old_state": MagicMock(state="unavailable"),
        "new_state": MagicMock(state="available"),
    }
    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock) as mock_send:
        await fan._async_emitter_state_changed(reconnect_event)
        mock_send.assert_not_called()


@pytest.mark.asyncio
async def test_guarded_resync_ha_restart_no_spurious_transmission(mock_entry):
    """Test that an ordinary HA restart does not trigger spurious IR transmissions."""
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T10,
        emitter_id="infrared.living_blaster",
    )
    fan.entity_id = "fan.test_fan"
    fan.hass = MagicMock()

    assert fan._last_command_source == "Init"
    assert fan._last_command_time == 0.0
    assert fan._last_requested_action is None

    reconnect_event = MagicMock(spec=Event)
    reconnect_event.data = {
        "old_state": MagicMock(state="unavailable"),
        "new_state": MagicMock(state="available"),
    }
    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock) as mock_send:
        await fan._async_emitter_state_changed(reconnect_event)
        mock_send.assert_not_called()


@pytest.mark.asyncio
async def test_guarded_resync_flapping_no_rearm(mock_entry):
    """Test that repeated connection flaps do not recursively re-arm or re-trigger resync."""
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T10,
        emitter_id="infrared.living_blaster",
    )
    fan.entity_id = "fan.test_fan"
    fan.hass = MagicMock()

    # 1. User sets speed to 60% (Speed 3)
    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock) as mock_send, patch.object(fan, "async_write_ha_state"):
        mock_send.return_value = True
        await fan.async_set_percentage(60)
        assert fan._last_command_source == "HA"
        assert fan._last_requested_action == "3"

    # 2. First reconnect event
    reconnect_event1 = MagicMock(spec=Event)
    reconnect_event1.data = {
        "old_state": MagicMock(state="unavailable"),
        "new_state": MagicMock(state="available"),
    }

    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock) as mock_send1:
        mock_send1.return_value = True
        await fan._async_emitter_state_changed(reconnect_event1)
        mock_send1.assert_called_once_with("3")
        assert fan._last_requested_action is None
        assert fan._last_command_source == "Blaster Reconnect Resync"

    # 3. Flapping: Second reconnect event 30 seconds later
    reconnect_event2 = MagicMock(spec=Event)
    reconnect_event2.data = {
        "old_state": MagicMock(state="unavailable"),
        "new_state": MagicMock(state="available"),
    }

    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock) as mock_send2:
        await fan._async_emitter_state_changed(reconnect_event2)
        mock_send2.assert_not_called()


@pytest.mark.asyncio
async def test_fan_availability_tracks_emitter_and_switch(mock_entry):
    """Test that fan entity availability strictly tracks IR emitter and power switch availability."""
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T10,
        emitter_id="remote.living_blaster",
        power_switch="switch.fan_mains",
    )
    fan.entity_id = "fan.test_fan"
    fan.hass = MagicMock()

    blaster_state = MagicMock()
    blaster_state.state = "on"
    switch_state = MagicMock()
    switch_state.state = "on"

    def _get_state(entity_id):
        if entity_id == "remote.living_blaster":
            return blaster_state
        if entity_id == "switch.fan_mains":
            return switch_state
        return None

    fan.hass.states.get = _get_state

    # 1. Both online -> available
    assert fan.available is True

    # 2. IR blaster becomes unavailable -> fan unavailable
    blaster_state.state = "unavailable"
    assert fan.available is False

    # 3. IR blaster comes back online -> fan available
    blaster_state.state = "on"
    assert fan.available is True

    # 4. Power switch becomes unavailable -> fan unavailable
    switch_state.state = "unavailable"
    assert fan.available is False


@pytest.mark.asyncio
async def test_rapid_toggle_activates_mains_switch(mock_entry):
    """Test that rapid OFF then ON activates mains switch even if switch state still reports 'on'."""
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T10,
        emitter_id="remote.living_blaster",
        power_switch="switch.fan_mains",
    )
    fan.entity_id = "fan.test_fan"
    fan.hass = MagicMock()
    fan.hass.services.async_call = AsyncMock()

    # Switch state in HA is still reporting 'on' (e.g. latency in relay report)
    switch_state = MagicMock(state="on")
    fan.hass.states.get = MagicMock(return_value=switch_state)

    with patch.object(fan, "async_write_ha_state"), patch("asyncio.sleep", new_callable=AsyncMock):
        # 1. Turn OFF -> should call switch.turn_off and set target state to 'off'
        await fan.async_turn_off()
        assert fan._target_power_switch_state == "off"
        fan.hass.services.async_call.assert_called_with(
            "switch",
            "turn_off",
            {"entity_id": "switch.fan_mains"},
            context=fan._context,
        )

        # 2. Immediately turn back ON while switch_state is still reporting 'on'
        fan.hass.services.async_call.reset_mock()
        with patch.object(fan, "_send_ir_command", new_callable=AsyncMock) as mock_send:
            mock_send.return_value = True
            await fan.async_turn_on()

            # Must call switch.turn_on because target state was 'off'
            fan.hass.services.async_call.assert_called_with(
                "switch",
                "turn_on",
                {"entity_id": "switch.fan_mains"},
                context=fan._context,
            )
            assert fan._target_power_switch_state == "on"


@pytest.mark.asyncio
async def test_guarded_resync_toggle_power_not_resynced(mock_entry):
    """Test that toggle-only Power command is never retransmitted on reconnect for non-Orient models."""
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T10,
        emitter_id="infrared.living_blaster",
    )
    fan.entity_id = "fan.test_fan"
    fan.hass = MagicMock()

    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock) as mock_send, patch.object(
        fan, "async_write_ha_state"
    ):
        mock_send.return_value = True
        await fan.async_turn_off()
        # Toggle Power must NEVER be recorded in _last_requested_action
        assert fan._last_requested_action is None
        mock_send.assert_called_once_with("Power")

    # Emitter reconnect event occurs
    reconnect_event = MagicMock(spec=Event)
    reconnect_event.data = {
        "old_state": MagicMock(state="unavailable"),
        "new_state": MagicMock(state="available"),
    }

    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock) as mock_resync:
        await fan._async_emitter_state_changed(reconnect_event)
        mock_resync.assert_not_called()

    # Defense-in-depth: even if _last_requested_action somehow held "Power", reconnect handler must reject it
    fan._last_command_source = "HA"
    fan._last_requested_action = "Power"
    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock) as mock_resync:
        await fan._async_emitter_state_changed(reconnect_event)
        mock_resync.assert_not_called()
        assert fan._last_requested_action is None


@pytest.mark.asyncio
async def test_guarded_resync_toggle_presets_not_resynced(mock_entry):
    """Test that cyclic and toggle presets (Speed Adjust, LED Light, Reverse Mode) are not resynced."""
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_ATOMBERG,
        emitter_id="infrared.living_blaster",
    )
    fan.entity_id = "fan.test_fan"
    fan.hass = MagicMock()

    # 1. LED Light toggle preset
    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock) as mock_send, patch.object(
        fan, "async_write_ha_state"
    ):
        mock_send.return_value = True
        await fan.async_set_preset_mode("LED Light")
        assert fan._last_requested_action is None
        mock_send.assert_called_once_with("LED Light")

    reconnect_event = MagicMock(spec=Event)
    reconnect_event.data = {
        "old_state": MagicMock(state="unavailable"),
        "new_state": MagicMock(state="available"),
    }

    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock) as mock_resync:
        await fan._async_emitter_state_changed(reconnect_event)
        mock_resync.assert_not_called()

    # 2. Reverse Mode on T12/6
    fan_t12 = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T12_6,
        emitter_id="infrared.living_blaster",
    )
    fan_t12.entity_id = "fan.test_fan"
    fan_t12.hass = MagicMock()

    with patch.object(fan_t12, "_send_ir_command", new_callable=AsyncMock) as mock_send, patch.object(
        fan_t12, "async_write_ha_state"
    ):
        mock_send.return_value = True
        await fan_t12.async_set_preset_mode("Reverse Mode")
        assert fan_t12._last_requested_action is None
        assert fan_t12.preset_mode == "Reverse Mode"
        mock_send.assert_called_once_with("Reverse Mode")

    with patch.object(fan_t12, "_send_ir_command", new_callable=AsyncMock) as mock_resync:
        await fan_t12._async_emitter_state_changed(reconnect_event)
        mock_resync.assert_not_called()


@pytest.mark.asyncio
async def test_send_ir_command_auto_detect_entity_registry_broadlink(mock_entry):
    """Test that renamed entity (without 'broadlink' in name) auto-detects to broadlink via entity registry."""
    from custom_components.superfan_ir.const import IR_FORMAT_AUTO
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T10,
        emitter_id="remote.living_room_blaster",
        ir_format=IR_FORMAT_AUTO,
    )
    fan.entity_id = "fan.test_fan"
    fan.hass = MagicMock()
    fan.hass.services.async_call = AsyncMock()

    mock_reg = MagicMock()
    mock_entry_reg = MagicMock()
    mock_entry_reg.platform = "broadlink"
    mock_reg.async_get.return_value = mock_entry_reg

    with patch("homeassistant.helpers.entity_registry.async_get", return_value=mock_reg):
        await fan._send_ir_command("1")

    fan.hass.services.async_call.assert_called_once()
    domain, service, service_data = fan.hass.services.async_call.call_args[0]
    kwargs = fan.hass.services.async_call.call_args[1]
    assert domain == "remote"
    assert service == "send_command"
    assert service_data["entity_id"] == "remote.living_room_blaster"
    assert service_data["command"][0].startswith("b64:")
    assert kwargs.get("blocking") is True


@pytest.mark.asyncio
async def test_send_ir_command_auto_detect_entity_registry_tasmota(mock_entry):
    """Test that entity with platform 'tasmota' in registry auto-detects to tasmota."""
    from custom_components.superfan_ir.const import IR_FORMAT_AUTO
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T10,
        emitter_id="remote.living_room_blaster",
        ir_format=IR_FORMAT_AUTO,
    )
    fan.entity_id = "fan.test_fan"
    fan.hass = MagicMock()
    fan.hass.services.async_call = AsyncMock()

    mock_reg = MagicMock()
    mock_entry_reg = MagicMock()
    mock_entry_reg.platform = "tasmota"
    mock_reg.async_get.return_value = mock_entry_reg

    with patch("homeassistant.helpers.entity_registry.async_get", return_value=mock_reg):
        await fan._send_ir_command("1")

    fan.hass.services.async_call.assert_called_once()
    domain, service, service_data = fan.hass.services.async_call.call_args[0]
    kwargs = fan.hass.services.async_call.call_args[1]
    assert domain == "remote"
    assert service == "send_command"
    assert service_data["entity_id"] == "remote.living_room_blaster"
    from custom_components.superfan_ir.ir import SuperfanNEC
    assert service_data["command"][0] == SuperfanNEC.get_tasmota_payload("1", MODEL_T10)["Data"]
    assert kwargs.get("blocking") is True


@pytest.mark.asyncio
async def test_send_ir_command_tasmota_mqtt_topic(mock_entry):
    """Test that Tasmota format with an MQTT topic dispatches via mqtt.publish with full JSON payload."""
    import json
    from custom_components.superfan_ir.const import IR_FORMAT_TASMOTA
    from custom_components.superfan_ir.ir import SuperfanNEC

    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_ATOMBERG,
        emitter_id="cmnd/tasmota_fan_ir/IRsend",
        ir_format=IR_FORMAT_TASMOTA,
    )
    fan.entity_id = "fan.atomberg_fan"
    fan.hass = MagicMock()
    fan.hass.services.has_service.return_value = True
    fan.hass.services.async_call = AsyncMock()
    fan.hass.states.get.return_value = None

    # Availability must be True even if states.get returns None for MQTT topic
    assert fan.available is True

    await fan._send_ir_command("1")

    fan.hass.services.async_call.assert_called_once()
    domain, service, service_data = fan.hass.services.async_call.call_args[0]
    kwargs = fan.hass.services.async_call.call_args[1]

    assert domain == "mqtt"
    assert service == "publish"
    assert service_data["topic"] == "cmnd/tasmota_fan_ir/IRsend"

    expected_payload = SuperfanNEC.get_tasmota_payload("1", MODEL_ATOMBERG)
    assert json.loads(service_data["payload"]) == expected_payload
    assert kwargs.get("blocking") is True


@pytest.mark.asyncio
async def test_send_ir_command_tasmota_missing_mqtt_service_raises(mock_entry):
    """Test that missing mqtt.publish service raises HomeAssistantError."""
    from custom_components.superfan_ir.const import IR_FORMAT_TASMOTA
    from homeassistant.exceptions import HomeAssistantError

    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_ATOMBERG,
        emitter_id="cmnd/tasmota_fan_ir/IRsend",
        ir_format=IR_FORMAT_TASMOTA,
    )
    fan.entity_id = "fan.atomberg_fan"
    fan.hass = MagicMock()
    fan.hass.services.has_service.return_value = False

    with pytest.raises(HomeAssistantError, match="MQTT service 'mqtt.publish' is not available"):
        await fan._send_ir_command("1")


@pytest.mark.asyncio
async def test_async_added_to_hass_skips_mqtt_topic_listeners(mock_entry):
    """Test that async_added_to_hass does not register state change listeners for MQTT topics."""
    from custom_components.superfan_ir.const import IR_FORMAT_TASMOTA

    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_ATOMBERG,
        emitter_id="cmnd/tasmota_fan_ir/IRsend",
        ir_format=IR_FORMAT_TASMOTA,
    )
    fan.entity_id = "fan.atomberg_fan"
    fan.hass = MagicMock()
    fan.async_get_last_state = AsyncMock(return_value=None)

    with patch("custom_components.superfan_ir.fan.async_track_state_change_event") as mock_track:
        await fan.async_added_to_hass()
        mock_track.assert_not_called()


@pytest.mark.asyncio
async def test_async_added_to_hass_registers_mqtt_connection_listener(mock_entry):
    """Test that fan registers MQTT_CONNECTION_STATE dispatcher and handles updates."""
    from custom_components.superfan_ir.const import IR_FORMAT_TASMOTA

    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_ATOMBERG,
        emitter_id="cmnd/tasmota_fan_ir/IRsend",
        ir_format=IR_FORMAT_TASMOTA,
    )
    fan.entity_id = "fan.atomberg_fan"
    fan.hass = MagicMock()
    fan.async_get_last_state = AsyncMock(return_value=None)

    with patch("homeassistant.helpers.dispatcher.async_dispatcher_connect") as mock_dispatch:
        await fan.async_added_to_hass()
        mock_dispatch.assert_called_once()
        signal_arg = mock_dispatch.call_args[0][1]
        assert signal_arg == "mqtt_connection_state"
        callback_arg = mock_dispatch.call_args[0][2]

        with patch.object(fan, "async_write_ha_state") as mock_write:
            callback_arg(False)
            mock_write.assert_called_once()


@pytest.mark.asyncio
async def test_configurable_boot_delay(mock_entry):
    """Test that configured boot delay is honored when turning on power switch."""
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T10,
        emitter_id="infrared.living_blaster",
        power_switch="switch.fan_smart_plug",
        boot_delay=2.5,
    )
    fan.entity_id = "fan.master_bedroom_fan"
    fan.hass = MagicMock()
    fan.hass.services.async_call = AsyncMock()

    switch_state = MagicMock()
    switch_state.state = "off"
    fan.hass.states.get.return_value = switch_state

    with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep, patch.object(
        fan, "_send_ir_command", new_callable=AsyncMock
    ) as mock_send, patch.object(fan, "async_write_ha_state"):
        await fan.async_turn_on()
        mock_sleep.assert_called_with(2.5)
        mock_send.assert_called_with("3")


@pytest.mark.asyncio
async def test_async_setup_entry_backend_backward_compatibility():
    """Test that legacy CONF_BACKEND translates to correct IR format."""
    from custom_components.superfan_ir.fan import async_setup_entry
    from custom_components.superfan_ir.const import (
        BACKEND_INFRARED,
        BACKEND_REMOTE,
        CONF_BACKEND,
        IR_FORMAT_RAW,
        IR_FORMAT_TUYA,
    )

    hass = MagicMock()

    # Case 1: Legacy Infrared backend
    entry1 = MagicMock()
    entry1.entry_id = "test_entry_1"
    entry1.title = "Legacy Fan 1"
    entry1.data = {
        CONF_BACKEND: BACKEND_INFRARED,
        "emitter_entity_id": "infrared.blaster",
        "fan_model": MODEL_T10,
    }
    entry1.options = {}

    added_entities1 = []
    await async_setup_entry(hass, entry1, lambda entities: added_entities1.extend(entities))
    assert len(added_entities1) == 1
    assert added_entities1[0]._ir_format == IR_FORMAT_RAW

    # Case 2: Legacy Remote (Tuya) backend
    entry2 = MagicMock()
    entry2.entry_id = "test_entry_2"
    entry2.title = "Legacy Fan 2"
    entry2.data = {
        CONF_BACKEND: BACKEND_REMOTE,
        "emitter_entity_id": "remote.blaster",
        "fan_model": MODEL_T10,
    }
    entry2.options = {}

    added_entities2 = []
    await async_setup_entry(hass, entry2, lambda entities: added_entities2.extend(entities))
    assert len(added_entities2) == 1
    assert added_entities2[0]._ir_format == IR_FORMAT_TUYA


@pytest.mark.asyncio
async def test_is_esphome_2026_10_or_newer_util():
    """Test CalVer detection for ESPHome 2026.10+ firmware in utils."""
    from custom_components.superfan_ir.utils import is_esphome_2026_10_or_newer

    hass = MagicMock()
    with patch("homeassistant.helpers.entity_registry.async_get") as mock_er, \
         patch("homeassistant.helpers.device_registry.async_get") as mock_dr:
        
        mock_ent = MagicMock()
        mock_ent.device_id = "device_123"
        mock_ent.platform = "esphome"
        mock_er.return_value.async_get.return_value = mock_ent

        mock_dev = MagicMock()
        mock_dr.return_value.async_get.return_value = mock_dev

        # Test 2026.10.0
        mock_dev.sw_version = "2026.10.0"
        assert is_esphome_2026_10_or_newer(hass, "infrared.blaster") is True

        # Test 2026.10.0b1 (Beta version)
        mock_dev.sw_version = "2026.10.0b1"
        assert is_esphome_2026_10_or_newer(hass, "infrared.blaster") is True

        # Test 2026.11.0
        mock_dev.sw_version = "2026.11.0"
        assert is_esphome_2026_10_or_newer(hass, "infrared.blaster") is True

        # Test 2027.1.0
        mock_dev.sw_version = "2027.1.0"
        assert is_esphome_2026_10_or_newer(hass, "infrared.blaster") is True

        # Test 2026.9.1 (older)
        mock_dev.sw_version = "2026.9.1"
        assert is_esphome_2026_10_or_newer(hass, "infrared.blaster") is False

        # Test 2025.12.4 (older year)
        mock_dev.sw_version = "2025.12.4"
        assert is_esphome_2026_10_or_newer(hass, "infrared.blaster") is False

        # Test None / missing
        mock_dev.sw_version = None
        assert is_esphome_2026_10_or_newer(hass, "infrared.blaster") is False


@pytest.mark.asyncio
async def test_is_blaster_available_by_sensor_util():
    """Test availability sensor evaluation logic in utils."""
    from custom_components.superfan_ir.utils import is_blaster_available_by_sensor

    # None / empty returns True
    assert is_blaster_available_by_sensor(None, None) is True
    assert is_blaster_available_by_sensor("on", None) is True
    assert is_blaster_available_by_sensor(None, "binary_sensor.blaster") is True

    # Standard switch / plug / presence sensor (normal logic: 'on' = available, 'off' = unavailable)
    switch_id = "switch.ir_blaster_plug"
    assert is_blaster_available_by_sensor("on", switch_id) is True
    assert is_blaster_available_by_sensor("off", switch_id) is False
    assert is_blaster_available_by_sensor("unavailable", switch_id) is False

    # Device tracker (presence logic: 'home' = available, 'not_home' = unavailable)
    tracker_id = "device_tracker.ir_blaster"
    assert is_blaster_available_by_sensor("home", tracker_id) is True
    assert is_blaster_available_by_sensor("not_home", tracker_id) is False
    assert is_blaster_available_by_sensor("unavailable", tracker_id) is False


@pytest.mark.asyncio
async def test_superfan_availability_entity_and_power(mock_entry):
    """Test that SuperfanEntity respects availability_entity_id and triggers reconnect resync."""
    from homeassistant.exceptions import HomeAssistantError
    from custom_components.superfan_ir.const import CONF_AVAILABILITY_ENTITY_ID

    mock_entry.data[CONF_AVAILABILITY_ENTITY_ID] = "switch.smart_plug"
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T10,
        backend=BACKEND_INFRARED,
        emitter_id="infrared.living_blaster",
    )
    fan.entity_id = "fan.test_fan"
    fan.hass = MagicMock()
    fan.hass.states.get.side_effect = lambda eid: MagicMock(state="available") if eid == "infrared.living_blaster" else MagicMock(state="on")

    assert fan.available is True

    # Power off blaster
    fan.hass.states.get.side_effect = lambda eid: MagicMock(state="available") if eid == "infrared.living_blaster" else MagicMock(state="off")
    assert fan.available is False

    # Attempting to send command while offline raises HomeAssistantError
    with pytest.raises(HomeAssistantError, match="unavailable per"):
        await fan._send_ir_command("Power")

    # Smart plug turns ON (i.e. restored) -> triggers resync
    event = MagicMock(spec=Event)
    event.data = {
        "entity_id": "switch.smart_plug",
        "old_state": MagicMock(state="off"),
        "new_state": MagicMock(state="on"),
    }
    with patch.object(fan, "_async_trigger_reconnect_resync", new_callable=AsyncMock) as mock_resync:
        await fan._async_availability_state_changed(event)
        mock_resync.assert_called_once()


@pytest.mark.asyncio
async def test_superfan_esphome_2026_10_timeout(mock_entry):
    """Test that ESPHome 2026.10+ enforces 2.5s completion timeout and raises HomeAssistantError."""
    import asyncio
    from homeassistant.exceptions import HomeAssistantError

    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T10,
        backend=BACKEND_INFRARED,
        emitter_id="infrared.living_blaster",
    )
    fan.entity_id = "fan.test_fan"
    fan.hass = MagicMock()
    fan.hass.states.get.return_value = MagicMock(state="available")

    with patch("custom_components.superfan_ir.fan.is_esphome_2026_10_or_newer", return_value=True):
        async def mock_timeout_call(*args, **kwargs):
            raise asyncio.TimeoutError()

        with patch("homeassistant.components.infrared.helpers.async_send_command", side_effect=mock_timeout_call):
            with pytest.raises(HomeAssistantError, match="timed out"):
                await fan._send_ir_command("Power")


@pytest.mark.asyncio
async def test_mqtt_availability_lwt_override_and_resync(mock_entry):
    """Test that Tasmota LWT MQTT availability updates fan availability and triggers reconnect resync."""
    from custom_components.superfan_ir.__init__ import SuperfanEntryData
    from custom_components.superfan_ir.const import (
        CONF_AVAILABILITY_TOPIC,
        DOMAIN,
        IR_FORMAT_TASMOTA,
    )

    mock_entry.data[CONF_AVAILABILITY_TOPIC] = "tele/tasmota_ir/LWT"
    entry_data = SuperfanEntryData(mock_entry)

    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_ATOMBERG,
        emitter_id="cmnd/tasmota_ir/IRsend",
        ir_format=IR_FORMAT_TASMOTA,
        availability_topic="tele/tasmota_ir/LWT",
    )
    fan.entity_id = "fan.tasmota_fan"
    fan.hass = MagicMock()
    fan.hass.data = {DOMAIN: {mock_entry.entry_id: entry_data}}
    fan.async_get_last_state = AsyncMock(return_value=None)

    await fan.async_added_to_hass()

    # Initial state is available
    assert fan.available is True

    # Offline LWT message sets override to False -> fan becomes unavailable
    entry_data.set_blaster_override(False)
    assert fan.available is False

    # Online LWT message sets override to True -> fan becomes available and schedules resync
    with patch.object(fan, "_async_trigger_reconnect_resync", new_callable=AsyncMock) as mock_resync:
        entry_data.set_blaster_override(True)
        assert fan.available is True
        # Verify reconnect resync was scheduled via async_create_task
        assert fan.hass.async_create_task.called
        for call in fan.hass.async_create_task.call_args_list:
            coro = call[0][0]
            coro.close()


@pytest.mark.asyncio
async def test_async_setup_entry_subscribes_availability_topic(mock_entry):
    """Test that async_setup_entry subscribes to availability_topic and toggles override."""
    import homeassistant.components.mqtt as mqtt_mod
    from custom_components.superfan_ir import async_setup_entry
    from custom_components.superfan_ir.const import CONF_AVAILABILITY_TOPIC, DOMAIN

    mock_entry.data[CONF_AVAILABILITY_TOPIC] = "tele/living_tasmota/LWT"

    hass = MagicMock()
    hass.data = {}
    hass.config_entries.async_forward_entry_setups = AsyncMock(return_value=True)

    await async_setup_entry(hass, mock_entry)

    assert "tele/living_tasmota/LWT" in mqtt_mod.subscriptions
    callback_fn = mqtt_mod.subscriptions["tele/living_tasmota/LWT"]

    entry_data = hass.data[DOMAIN][mock_entry.entry_id]
    assert entry_data.ir_blaster_available_override is True

    # Simulate Offline MQTT message
    msg_offline = MagicMock()
    msg_offline.payload = "Offline"
    callback_fn(msg_offline)
    assert entry_data.ir_blaster_available_override is False

    # Simulate Online MQTT message
    msg_online = MagicMock()
    msg_online.payload = "Online"
    callback_fn(msg_online)
    assert entry_data.ir_blaster_available_override is True


def test_ir_receiver_subscribe_logs_debug_during_startup(mock_entry, caplog):
    """Test deferred IR receiver subscription logs DEBUG while HA is starting."""
    import logging
    import sys
    import types
    from homeassistant.exceptions import HomeAssistantError

    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T10,
        backend=BACKEND_INFRARED,
        emitter_id="infrared.living_blaster",
        receiver_id="infrared.room_2_ir_blaster_ir_receiver",
    )
    fan.hass = MagicMock()
    fan.hass.is_running = False
    fan._receiver_subscribed = False

    ir_mod = types.ModuleType("homeassistant.components.infrared")
    ir_mod.async_subscribe_receiver = MagicMock(
        side_effect=HomeAssistantError(
            "Infrared receiver entity `infrared.room_2_ir_blaster_ir_receiver` not found"
        )
    )

    with (
        patch.dict(sys.modules, {"homeassistant.components.infrared": ir_mod}),
        caplog.at_level(logging.DEBUG, logger="custom_components.superfan_ir.fan"),
    ):
        result = fan._try_subscribe_ir_receiver()

    assert result is False
    assert fan._receiver_subscribed is False
    assert any(r.levelno == logging.DEBUG and "not ready during startup" in r.message for r in caplog.records)
    assert not any(r.levelno >= logging.WARNING for r in caplog.records)


def test_ir_receiver_subscribe_logs_warning_when_running(mock_entry, caplog):
    """Test IR receiver subscription failure logs WARNING once HA is running."""
    import logging
    import sys
    import types
    from homeassistant.exceptions import HomeAssistantError

    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T10,
        backend=BACKEND_INFRARED,
        emitter_id="infrared.living_blaster",
        receiver_id="infrared.room_2_ir_blaster_ir_receiver",
    )
    fan.hass = MagicMock()
    fan.hass.is_running = True
    fan._receiver_subscribed = False

    ir_mod = types.ModuleType("homeassistant.components.infrared")
    ir_mod.async_subscribe_receiver = MagicMock(
        side_effect=HomeAssistantError(
            "Infrared receiver entity `infrared.room_2_ir_blaster_ir_receiver` not found"
        )
    )

    with (
        patch.dict(sys.modules, {"homeassistant.components.infrared": ir_mod}),
        caplog.at_level(logging.DEBUG, logger="custom_components.superfan_ir.fan"),
    ):
        result = fan._try_subscribe_ir_receiver()

    assert result is False
    assert fan._receiver_subscribed is False
    assert any(r.levelno == logging.WARNING and "Could not subscribe" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_reverse_mode_updates_preset_state_and_ir_receiver(mock_entry):
    """Test Reverse Mode sets preset_mode via both HA command and IR receiver."""
    fan = SuperfanEntity(
        entry=mock_entry,
        fan_model=MODEL_T12_6,
        backend=BACKEND_INFRARED,
        emitter_id="infrared.living_blaster",
        receiver_id="sensor.esphome_ir_receiver",
    )
    fan.entity_id = "fan.test_t12_fan"
    fan.hass = MagicMock()
    fan.hass.services.async_call = AsyncMock()

    # HA command path: Reverse Mode is a fixed-speed running preset
    with patch.object(fan, "_send_ir_command", new_callable=AsyncMock) as mock_send, patch.object(
        fan, "async_write_ha_state"
    ) as mock_write:
        mock_send.return_value = True
        await fan.async_set_preset_mode("Reverse Mode")
        assert fan.is_on is True
        assert fan.preset_mode == "Reverse Mode"
        assert fan._last_preset_mode == "Reverse Mode"
        assert fan.percentage is None
        mock_write.assert_called()

    # Reset state and verify physical IR receiver path (Superfan addr=0xDF00, cmd=0x8C)
    fan._attr_is_on = False
    fan._attr_preset_mode = None
    fan._last_preset_mode = None
    fan._attr_percentage = 50
    fan._last_command_time = 0.0

    event_handled = False
    with patch.object(fan, "async_write_ha_state") as mock_write:
        event_handled = fan._apply_decoded_nec(0xDF00, 0x8C)
        assert event_handled is True
        assert fan.is_on is True
        assert fan.preset_mode == "Reverse Mode"
        assert fan._last_preset_mode == "Reverse Mode"
        assert fan.percentage is None
        mock_write.assert_called()




