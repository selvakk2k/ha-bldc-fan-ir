import base64
from struct import unpack
import pytest

from custom_components.superfan_ir.ir import (
    SuperfanNEC,
    SUPERFAN_ADDRESS,
    ATOMBERG_ADDRESS,
    NEC_HDR_MARK,
    NEC_HDR_SPACE,
)
from custom_components.superfan_ir.const import (
    MODEL_ATOMBERG,
    MODEL_T10,
)


def test_command_byte_lookups():
    # Superfan
    assert SuperfanNEC.get_command_byte("Power", MODEL_T10) == 0x98
    assert SuperfanNEC.get_command_byte("Low", MODEL_T10) == 0x94

    # Atomberg
    assert SuperfanNEC.get_command_byte("Power", MODEL_ATOMBERG) == 0x6E
    assert SuperfanNEC.get_command_byte("Boost", MODEL_ATOMBERG) == 0x70


def test_nec_addresses():
    assert SuperfanNEC.get_address(MODEL_T10) == 0x00DF
    assert SuperfanNEC.get_address(MODEL_ATOMBERG) == 0x00F3


def test_raw_timings_structure():
    for m in [MODEL_T10, MODEL_ATOMBERG]:
        timings = SuperfanNEC.get_raw_timings("Power", m)
        assert len(timings) == 140  # 2 full 32-bit frames (68*2) + repeat frame (4)
        assert timings[0] == NEC_HDR_MARK
        assert timings[1] == NEC_HDR_SPACE


def test_tuya_and_broadlink_encoding():
    b64_tuya = SuperfanNEC.get_tuya_base64("Power", MODEL_T10)
    assert b64_tuya.startswith("b64:")

    b64_broadlink = SuperfanNEC.get_broadlink_base64("Power", MODEL_T10)
    raw = base64.b64decode(b64_broadlink)
    assert raw[0] == 0x26

    # Verify Broadlink Atomberg packet
    b64_atomberg = SuperfanNEC.get_broadlink_base64("Power", MODEL_ATOMBERG)
    raw_atomberg = base64.b64decode(b64_atomberg)
    assert raw_atomberg[0] == 0x26


def test_pronto_and_tasmota():
    pronto = SuperfanNEC.get_pronto_hex("Power", MODEL_ATOMBERG)
    assert pronto.startswith("0000 006D")

    # Known vector regression test (LG TV Power [0x04, 0xFB, 0x08, 0xF7] -> 0x20DF10EF)
    known_vector = [0x04, 0xFB, 0x08, 0xF7]
    reversed_hex = f"0x{''.join(f'{SuperfanNEC.reverse_byte_bits(b):02X}' for b in known_vector)}"
    assert reversed_hex == "0x20DF10EF"

    # Superfan Power (wire: 0x00DF9867 -> Tasmota MSB: 0x00FB19E6)
    tasmota_superfan = SuperfanNEC.get_tasmota_payload("Power", MODEL_T10)
    assert tasmota_superfan["Data"] == "0x00FB19E6"

    # Atomberg Power (wire: 0x00F3916E -> Tasmota MSB: 0x00CF8976)
    tasmota_atomberg = SuperfanNEC.get_tasmota_payload("Power", MODEL_ATOMBERG)
    assert tasmota_atomberg["Data"] == "0x00CF8976"


def test_nec_decoding():
    assert SuperfanNEC.decode_nec(SUPERFAN_ADDRESS, 0x98) == "Power"
    assert SuperfanNEC.decode_nec(ATOMBERG_ADDRESS, 0x6E) == "Power"


def test_atomberg_command_bytes_no_collision():
    from custom_components.superfan_ir.ir import ATOMBERG_COMMAND_BYTES

    command_bytes = set(ATOMBERG_COMMAND_BYTES.values())
    for cmd in command_bytes:
        inv = (~cmd) & 0xFF
        assert inv not in command_bytes, f"Collision detected: cmd 0x{cmd:02X} inverse 0x{inv:02X} is also a command"
