"""32-Bit NEC Infrared Protocol Engine for Indian BLDC Ceiling Fans.

Supported 38kHz NEC Carrier Protocols:
- Superfan (T12/6 & T10): 16-bit address 0x00DF (Hardware-Verified, Physical Remote Capture)
- Atomberg (Renesa, Efficio, Aris, Studio): 16-bit address 0x00F3 (Captured / SmartIR-Sourced)

Transports Supported:
- Home Assistant Native Infrared (Raw duration microsecond arrays via infrared.*)
- Broadlink Base64 (0x26 packet format)
- Tuya Base64 (little-endian uint16 byte stream)
- Pronto Hex (Universal CCF 0000 006D format)
- Tasmota MQTT JSON (NEC 32-bit hex with per-byte bit reversal for IRremoteESP8266)
"""
from __future__ import annotations

import base64
import struct
from typing import Any

from .const import (
    MODEL_ATOMBERG,
    MODEL_T10,
    MODEL_T12_6,
)

# Standard 38kHz NEC timing constants (in microseconds)
NEC_HDR_MARK = 9000
NEC_HDR_SPACE = 4500
NEC_BIT_MARK = 560
NEC_ONE_SPACE = 1690
NEC_ZERO_SPACE = 560
NEC_RPT_SPACE = 2250

SUPERFAN_ADDRESS = 0x00DF
ATOMBERG_ADDRESS = 0x00F3

# 1. Superfan Command Bytes
SUPERFAN_COMMAND_BYTES: dict[str, int] = {
    "Power": 0x98,
    "1": 0x94,
    "2": 0x99,
    "3": 0x95,
    "4": 0x9A,
    "5": 0x96,
    "Low": 0x94,
    "Medium": 0x95,
    "High": 0x96,
    "2 Hour Timer": 0x9F,
    "2hr Timer": 0x9F,
    "6 Hour Timer": 0x9B,
    "6hr Timer": 0x9B,
    "Breeze Mode": 0x9E,
    "Speed Adjust": 0x9C,
    "Wellness Mode": 0x91,
    "Reverse Mode": 0x8C,
    "AC Mix": 0x8D,
    "Eco Mode": 0x8E,
}

SUPERFAN_BYTE_TO_COMMAND: dict[int, str] = {
    0x98: "Power",
    0x94: "Low",
    0x99: "2",
    0x95: "Medium",
    0x9A: "4",
    0x96: "High",
    0x9F: "2 Hour Timer",
    0x9B: "6 Hour Timer",
    0x9E: "Breeze Mode",
    0x9C: "Speed Adjust",
    0x91: "Wellness Mode",
    0x8C: "Reverse Mode",
    0x8D: "AC Mix",
    0x8E: "Eco Mode",
}

# 2. Atomberg Command Bytes (Hardware verified)
ATOMBERG_COMMAND_BYTES: dict[str, int] = {
    "Power": 0x6E,
    "1": 0x74,
    "2": 0x6F,
    "3": 0x75,
    "4": 0x6C,
    "5": 0x77,
    "6": 0x70,
    "Boost": 0x70,
    "Sleep Mode": 0x71,
    "Sleep": 0x71,
    "Timer": 0x69,
    "LED Light": 0x68,
    "LED": 0x68,
    "Light": 0x68,
}

ATOMBERG_BYTE_TO_COMMAND: dict[int, str] = {
    0x6E: "Power",
    0x74: "1",
    0x6F: "2",
    0x75: "3",
    0x6C: "4",
    0x77: "5",
    0x70: "Boost",
    0x71: "Sleep Mode",
    0x69: "Timer",
    0x68: "LED Light",
}


class SuperfanNEC:
    """Encoder and decoder for Indian BLDC fan NEC IR signals."""

    @staticmethod
    def get_address(model: str | None = None) -> int:
        """Get the 16-bit NEC address for the model."""
        if model == MODEL_ATOMBERG or model == "Atomberg":
            return ATOMBERG_ADDRESS
        return SUPERFAN_ADDRESS

    @staticmethod
    def get_command_byte(command_name: str, model: str | None = None) -> int:
        """Get the 8-bit command byte for a command name and model."""
        if model == MODEL_ATOMBERG or model == "Atomberg":
            if command_name not in ATOMBERG_COMMAND_BYTES:
                raise ValueError(f"Unknown Atomberg command: {command_name}")
            return ATOMBERG_COMMAND_BYTES[command_name]

        if command_name not in SUPERFAN_COMMAND_BYTES:
            raise ValueError(f"Unknown Superfan command: {command_name}")
        return SUPERFAN_COMMAND_BYTES[command_name]

    @classmethod
    def decode_raw_timings(cls, timings: list[int | float]) -> tuple[int, int] | None:
        """Decode a 38kHz NEC raw microsecond timing list into (address, command)."""
        if not timings or len(timings) < 66:
            return None

        vals = [abs(float(t)) for t in timings]
        # Locate NEC header mark (~9000us) followed by header space (~4500us)
        start_idx = None
        for i in range(len(vals) - 65):
            if 7500 <= vals[i] <= 10500 and 3500 <= vals[i + 1] <= 5500:
                start_idx = i + 2
                break
        if start_idx is None:
            return None

        raw_bytes: list[int] = []
        idx = start_idx
        for _byte in range(4):
            val = 0
            for bit in range(8):
                if idx + 1 >= len(vals):
                    return None
                mark = vals[idx]
                space = vals[idx + 1]
                if not (200 <= mark <= 1000):
                    return None
                if 1100 <= space <= 2400:
                    val |= 1 << bit
                elif not (200 <= space <= 1000):
                    return None
                idx += 2
            raw_bytes.append(val)

        b0, b1, b2, b3 = raw_bytes
        addr = (b0 << 8) | b1
        # Atomberg uses [0x00, 0xF3, ~cmd, cmd] while other brands use [addr_hi, addr_lo, cmd, ~cmd]
        if addr == ATOMBERG_ADDRESS and ((~b2) & 0xFF) == b3:
            return (addr, b3)
        if ((~b2) & 0xFF) == b3:
            return (addr, b2)
        return None

    @classmethod
    def get_bytes_to_send(cls, command_name: str, model: str | None = None) -> list[int]:
        """Return the 4 NEC frame bytes [Addr0, Addr1, Cmd0, Cmd1] for the given model."""
        cmd_byte = cls.get_command_byte(command_name, model)
        addr = cls.get_address(model)
        inv_cmd = (~cmd_byte) & 0xFF

        if model == MODEL_ATOMBERG or model == "Atomberg":
            # Hardware verified (SmartIR 1160/1170 & physical remotes):
            # Atomberg sends address [0x00, 0xF3] and [inv_cmd, cmd_byte]
            return [0x00, 0xF3, inv_cmd, cmd_byte]

        return [(addr >> 8) & 0xFF, addr & 0xFF, cmd_byte, inv_cmd]

    @classmethod
    def get_raw_timings(
        cls,
        command_name: str,
        model: str | None = None,
        repeats: int = 2,
        include_repeat_frame: bool = True,
    ) -> list[int]:
        """Generate alternating microsecond durations [pulse, space, ...] for Home Assistant RawIRCommand with repeated NEC frames."""
        bytes_to_send = cls.get_bytes_to_send(command_name, model)
        timings: list[int] = []

        for rep in range(max(1, repeats)):
            timings.extend([NEC_HDR_MARK, NEC_HDR_SPACE])
            for b in bytes_to_send:
                for bit_idx in range(8):
                    bit = (b >> bit_idx) & 1
                    timings.append(NEC_BIT_MARK)
                    timings.append(NEC_ONE_SPACE if bit else NEC_ZERO_SPACE)

            # End bit of frame + lead-out gap
            timings.append(NEC_BIT_MARK)
            timings.append(42000 if rep < repeats - 1 else 30000)

        if include_repeat_frame:
            # NEC Repeat Frame (required for hardware receiver filtering on Superfan & Atomberg ICs)
            timings.extend([NEC_HDR_MARK, NEC_RPT_SPACE, NEC_BIT_MARK, 30000])
        return timings

    @classmethod
    def get_tuya_base64(cls, command_name: str, model: str | None = None) -> str:
        """Generate Tuya-compatible little-endian uint16 base64 payload."""
        timings = cls.get_raw_timings(command_name, model)
        payload = bytearray()
        for t in timings:
            payload.extend(struct.pack("<H", min(t, 65535)))
        return "b64:" + base64.b64encode(payload).decode("ascii")

    @classmethod
    def get_broadlink_base64(cls, command_name: str, model: str | None = None) -> str:
        """Generate Broadlink-compatible base64 IR payload (0x26 packet)."""
        # Emits 1 full NEC frame followed by the hardware repeat frame (72 transitions)
        timings = cls.get_raw_timings(command_name, model, repeats=1, include_repeat_frame=True)
        payload = bytearray()
        for t in timings:
            ticks = int(round(t / 30.5))
            if ticks < 256:
                payload.append(ticks)
            else:
                payload.append(0)
                payload.extend(struct.pack(">H", min(ticks, 65535)))
        payload.append(0x0D)
        payload.append(0x05)

        header = bytearray([0x26, 0x00])
        header.extend(struct.pack("<H", len(payload)))
        return base64.b64encode(header + payload).decode("ascii")

    @classmethod
    def get_pronto_hex(cls, command_name: str, model: str | None = None, freq: int = 38000) -> str:
        """Generate Pronto Hex (CCF) format string."""
        timings = cls.get_raw_timings(command_name, model, repeats=1, include_repeat_frame=True)
        timebase = 1000000.0 / freq
        pairs = len(timings) // 2
        words = [0x0000, 0x006D, pairs, 0x0000]
        for t in timings:
            cycles = int(round(t / timebase))
            words.append(min(cycles, 0xFFFF))
        return " ".join(f"{w:04X}" for w in words)

    @staticmethod
    def reverse_byte_bits(byte: int) -> int:
        """Reverse 8 bits of a byte (e.g. 0b10000000 -> 0b00000001)."""
        b = byte & 0xFF
        b = ((b & 0xF0) >> 4) | ((b & 0x0F) << 4)
        b = ((b & 0xCC) >> 2) | ((b & 0x33) << 2)
        b = ((b & 0xAA) >> 1) | ((b & 0x55) << 1)
        return b

    @classmethod
    def get_tasmota_payload(cls, command_name: str, model: str | None = None) -> dict[str, Any]:
        """Generate Tasmota IR MQTT JSON payload with per-byte bit-reversed hex for IRremoteESP8266."""
        bytes_to_send = cls.get_bytes_to_send(command_name, model)
        # Tasmota IRsend (IRremoteESP8266) transmits MSB-first, while physical NEC
        # protocol is LSB-first on the wire. Each byte must have its bits reversed.
        tasmota_bytes = [cls.reverse_byte_bits(b) for b in bytes_to_send]
        nec_hex = f"0x{tasmota_bytes[0]:02X}{tasmota_bytes[1]:02X}{tasmota_bytes[2]:02X}{tasmota_bytes[3]:02X}"
        return {
            "Protocol": "NEC",
            "Bits": 32,
            "Data": nec_hex,
        }

    @classmethod
    def decode_nec(cls, address: int, command: int, model: str | None = None) -> str | None:
        """Decode received NEC address and command byte into action, optionally scoped to model."""
        if model is not None:
            expected_addr = cls.get_address(model)
            swapped_addr = ((expected_addr & 0xFF) << 8) | ((expected_addr >> 8) & 0xFF)
            if address not in (expected_addr, swapped_addr):
                return None

        if address in (SUPERFAN_ADDRESS, 0xDF00):
            action = SUPERFAN_BYTE_TO_COMMAND.get(command)
            if not action:
                return None
            if model == MODEL_T10:
                t10_map = {
                    "Low": "1",
                    "Medium": "3",
                    "High": "5",
                    "2 Hour Timer": "2hr Timer",
                    "6 Hour Timer": "6hr Timer",
                }
                return t10_map.get(action, action)
            if model == MODEL_T12_6:
                t12_map = {
                    "2 Hour Timer": "2hr Timer",
                    "6 Hour Timer": "6hr Timer",
                }
                return t12_map.get(action, action)
            return action
        if address in (ATOMBERG_ADDRESS, 0x00F3, 0xF300):
            return ATOMBERG_BYTE_TO_COMMAND.get(command) or ATOMBERG_BYTE_TO_COMMAND.get((~command) & 0xFF)
        return None


# Backward-compatible alias
COMMAND_BYTES = SUPERFAN_COMMAND_BYTES
