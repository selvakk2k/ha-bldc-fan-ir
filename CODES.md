# Infrared Protocol & Code Provenance Reference

This document details the 32-bit NEC infrared carrier protocols, address byte configurations, and command byte maps for all supported Indian-market BLDC ceiling fans in the `superfan_ir` integration.

---

## 1. Protocol Architecture & Carrier Specification

All supported models utilize the **38kHz NEC Infrared Protocol** (LSB-first):
* **Header**: `9000µs` pulse + `4500µs` space
* **Logical 0**: `560µs` pulse + `560µs` space
* **Logical 1**: `560µs` pulse + `1690µs` space
* **Stop Bit**: `560µs` pulse
* **Structure**: 16-bit Address (`Addr_Low`, `Addr_High`) + 8-bit Command (`Cmd`) + 8-bit Inverted Command (`~Cmd`)

$$\text{32-bit NEC Frame} = [\text{Address (16-bit)}] + [\text{Command (8-bit)}] + [\text{Command Inverted (8-bit)}]$$

---

## 2. Supported Brands, Addresses & Verification Status

| Brand / Model Identifier | 16-Bit Address | Capture / Verification Provenance | Status |
| :--- | :--- | :--- | :--- |
| **Superfan (T12/6 Series)** | `0x00DF` | Physical Remote Capture | Hardware Verified (Captured) |
| **Superfan (T10 Series)** | `0x00DF` | Physical Remote Capture (ESPHome IR Receiver — all 10 buttons verified) | Hardware Verified (Captured) |
| **Atomberg (Renesa, Efficio, Studio, Aris)** | `0x00F3` | Physical Remote Capture & SmartIR 1160/1170 Cross-Check | Hardware Verified (Captured) |

---

## 3. Command Byte Tables (Hex)

> [!NOTE]
> **Logical Wire Order vs Tasmota Data Hex**: The 32-bit hex values in the tables below represent **logical wire order** (LSB-first transmission, as used by Raw IR, Broadlink base64, Tuya, and Pronto CCF). Tasmota's `IRsend` (`IRremoteESP8266`) streams MSB-first and requires each byte's bits to be reversed in its JSON `Data` field (e.g. Superfan Power `0x00DF9867` wire -> `0x00FB19E6` Tasmota; Atomberg Power `0x00F3916E` wire -> `0x00CF8976` Tasmota).

### Superfan (T10 & T12/6) — Address `0x00DF`
| Action / Speed | Command Byte | NEC 32-bit Wire Hex |
| :--- | :--- | :--- |
| **Power Toggle** | `0x98` | `0x00DF9867` |
| **Speed 1 / Low** | `0x94` | `0x00DF946B` |
| **Speed 2** | `0x99` | `0x00DF9966` |
| **Speed 3 / Medium** | `0x95` | `0x00DF956A` |
| **Speed 4** | `0x9A` | `0x00DF9A65` |
| **Speed 5 / High** | `0x96` | `0x00DF9669` |
| **2-Hour Timer** | `0x9F` | `0x00DF9F60` |
| **6-Hour Timer** | `0x9B` | `0x00DF9B64` |
| **Breeze Mode** | `0x9E` | `0x00DF9E61` |
| **Speed Adjust** | `0x9C` | `0x00DF9C63` |
| **Wellness Mode** | `0x91` | `0x00DF916E` |
| **Reverse Mode** | `0x8C` | `0x00DF8C73` |
| **AC Mix** | `0x8D` | `0x00DF8D72` |
| **Eco Mode** *(T12/6)* | `0x8E` | `0x00DF8E71` |

### Atomberg (Renesa, Efficio, Studio, Aris) — Address `0x00F3`
Frame format: `[0x00, 0xF3, ~Cmd, Cmd]`
| Action / Speed | Command Byte | NEC 32-bit Wire Hex |
| :--- | :--- | :--- |
| **Power Toggle** | `0x6E` | `0x00F3916E` |
| **Speed 1** | `0x74` | `0x00F38B74` |
| **Speed 2** | `0x6F` | `0x00F3906F` |
| **Speed 3** | `0x75` | `0x00F38A75` |
| **Speed 4** | `0x6C` | `0x00F3936C` |
| **Speed 5** | `0x77` | `0x00F38877` |
| **Boost / Speed 6** | `0x70` | `0x00F38F70` |
| **Sleep Mode** | `0x71` | `0x00F38E71` |
| **Timer** *(single button cycles durations; varies by model)* | `0x69` | `0x00F39669` |
| **LED Light** | `0x68` | `0x00F39768` |

---

## 4. Multi-Transport Output Formats Generated

* **Home Assistant Native Infrared (`infrared.*`)**: Microsecond duration pulse/space integers via `RawIRCommand`.
* **Broadlink Base64 (`remote.send_command`)**: `0x26` packet format encoded in Base64 (`b64:Jg...`).
* **Tuya Base64 (`remote.send_command`)**: Little-endian 16-bit integer pulse timings in Base64.
* **Pronto Hex**: Universal CCF format string (`0000 006D 0022 0000 ...`).
* **Tasmota MQTT**: JSON payload `{"Protocol": "NEC", "Bits": 32, "Data": "0x00FB19E6"}` (per-byte bit-reversed hex for IRremoteESP8266).
