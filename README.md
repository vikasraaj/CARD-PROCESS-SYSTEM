# CARD-PROCESS-SYSTEM

Industrial card personalisation station. One operator window drives the
Keyence KV PLC, the laser controller, the contact smart-card reader and the
NFC reader.

## Requirements

- Python 3.12+
- Windows (PC/SC readers, laser software)
- `pip install -r requirements.txt`

## Run

```bash
python main.py
```

## Build the EXE

Double-click `build.bat` (or run
`python -m PyInstaller --noconfirm --clean CardProcessSystem.spec`).

Output: `dist\CardProcessSystem.exe` — one file containing Python, PyQt6,
pyscard and the vendored `keyence_kv` package. Copy that single file to the
target PC and run it; no Python installation is needed there.

## Structure

```
main.py                     entry point
CardProcessSystem.spec      PyInstaller build spec (single-file EXE)
build.bat                   builds dist\CardProcessSystem.exe
app/
  state.py                  operator selections (mode, speed, machine state) + signals
  theme.py                  single palette + QSS stylesheet
  devices/                  hardware layer, one module per device
    base.py                 Device abstraction (status/log signals)
    plc.py                  PLC CONTROLLER  (Keyence KV Host Link)
    laser.py                LASER CONTROLLER (TCP server the laser dials into)
    nfc.py                  NFC READER      (RapidRadio RRHFOEM04 over TCP)
    contact.py              CONTACT READER  (PC/SC via pyscard)
  keyence_kv/               Keyence KV Host Link client library
  ui/
    main_window.py          window assembly (composition root)
    tab_bar.py              segmented page tabs
    toolbar.py              INITIALIZE / START / PAUSE / FINAL / RESET + speed
    devices_modes.py        first page: device cards + working modes
    testing.py              devices testing console (module test runs, laser test)
    error_panel.py          shared errors/log panel
    placeholder.py          pages not implemented yet
    widgets.py              shared small widgets
```

## Hardware defaults

| Device | Address | Notes |
|---|---|---|
| PLC CONTROLLER | `192.168.0.10:8501` | This PC connects out (Host Link TCP) |
| LASER CONTROLLER | port `1000` | Laser software connects to this PC |
| NFC READER | `192.168.1.200:9090` | This PC connects out |
| CONTACT READER | any PC/SC reader | Selected from the dropdown |

## Design

The code follows SOLID: every device implements the `Device` abstraction,
pages depend on signals instead of concrete widgets, and each module owns a
single responsibility (hardware, state, styling, layout). New hardware is a
new `Device` subclass; new pages are new widgets registered in
`main_window.py`.

## Git workflow

```bash
git add -A
git commit -m "message"
git push
```
