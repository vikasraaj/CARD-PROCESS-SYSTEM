# `scr3310v2` — Python Library for Identiv SCR3310 V2

Full-featured, cross-platform Python library for the **Identiv SCR3310 V2** contact desktop smart card reader (Part #: `905331`, Hardware `3.1`, Firmware `6.01`, USB `VID 0x04E6` / `PID 0x5116`), built on top of `pyscard`.

Standard `pyscard` only exposes basic PC/SC functions (`SCardConnect`, `SCardTransmit`, etc.). This library wraps **every documented SCR3310 V2 CCID escape command** in a reliable, validated, thread-safe Python API that works on **Windows, Linux, and macOS**.

## Installation

```bash
pip install pyscard
pip install -e .
```

## Enabling CCID Escape Commands (Important!)

Both Windows and Linux/macOS disable vendor escape commands (`SCardControl`) by default for security.

### Windows (10 / 11 / Server)
Add a `REG_DWORD` value named `EscapeCommandEnable` set to `1` under:

```
HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Enum\USB\VID_04E6&PID_5116\<DeviceInstance>\Device Parameters\WUDFUsbccidDriver
```

Then unplug and replug the reader.

> **Manual Erratum:** Page 20 of the Identiv Reference Manual v1.1 prints `PID_5816` in the registry path — that is a typo. The actual USB PID reported by the hardware and Sections 4.2.3.2 / 6.1.2.9 is **`0x5116`** (`PID_5116`).

### Linux (`pcsc-lite` / `libccid`)
Edit `/etc/libccid_Info.plist` (or `/usr/lib/pcsc/drivers/ifd-ccid.bundle/Contents/Info.plist`), enable bit 0 of `ifdDriverOptions` (e.g., `<string>0x0001</string>`), and restart `pcscd`:

```bash
sudo systemctl restart pcscd
```

### macOS
Same `ifdDriverOptions` flag in the CCID bundle `Info.plist`, then restart `pcscd` / reconnect reader.

## Quickstart

```python
from scr3310v2 import (
    SCR3310V2Reader,
    ReaderMode,
    PowerUpSequence,
    VoltageClass,
    ClockDivisor,
    WaitTimeType,
    GuardTimeType,
)

with SCR3310V2Reader() as reader:
    info = reader.get_info_extended()
    print(f"FW: {info.firmware_version}  S/N: {info.serial_number}")
    print(f"T=0: {info.supports_t0}, T=1: {info.supports_t1}")

    # Mode switching (ISO / EMV / SYNCHRONOUS)
    print("Current mode:", reader.get_mode().name)

    # Power-up voltage sequence & retry delay
    pwr = reader.get_power_up_settings()
    print(pwr.sequence.name, pwr.retry_delay_ms, pwr.voltage_classes)

    # Clock frequency (default divisor 10 = 4.8 MHz)
    print("Clock:", reader.get_clock_frequency_mhz(), "MHz")

    # Timing parameters
    print("ETU:", reader.get_etu())
    print("CWT:", reader.get_wait_time(WaitTimeType.CWT), "ETU")
    print("BWT:", reader.get_wait_time(WaitTimeType.BWT), "* 1.25ms")
    print("CGT:", reader.get_guard_time(GuardTimeType.CGT), "ETU")
    print("BGT:", reader.get_guard_time(GuardTimeType.BGT), "ETU")

    # Safe LED override (automatically restores firmware LED control on exit)
    with reader.led_override():
        reader.set_led(True)
```

## Working with a Smart Card (APDU)

```python
from scr3310v2 import SCR3310V2Reader

reader = SCR3310V2Reader()
try:
    reader.connect(direct=False)  # powers up inserted card
    print("ATR:", reader.get_atr().hex(" ").upper())

    resp = reader.transmit_apdu([0x00, 0xA4, 0x04, 0x00, 0x00])
    print(f"SW={resp.sw:04X} ({resp.status_description}) Data={resp.data.hex(' ').upper()}")
finally:
    reader.close()
```

## CLI Tool

```bash
scr3310v2 list
scr3310v2 info
scr3310v2 led blink
scr3310v2 atr
```

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```
