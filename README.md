# CARD-PROCESS-SYSTEM

Industrial card personalisation station. One operator window drives the
Keyence KV PLC, the laser controller, the contact smart-card reader and the
NFC reader.

## Documentation

- **[SPECIFICATION.md](SPECIFICATION.md)** — complete software specification: pages, devices, PLC memory map, colours, architecture, extension rules
- **[CHANGELOG.md](CHANGELOG.md)** — version history, updated with every upgrade
- This README — quick start, build and repository layout

Current version: **0.9.079** (`VX.X.XXX`, shown in the window title and the startup log).

## Requirements

- Python 3.12+
- Windows (PC/SC readers, laser software)
- `pip install -r requirements.txt` (PyQt6, pyscard)

## Run

```bash
python main.py
```

A splash with the Techware logo and a loading bar appears first, then the
main window opens maximised.

## Build the EXE

Double-click `build.bat` (or run
`python -m PyInstaller --noconfirm --clean CardProcessSystem.spec`).

Output: `dist\CardProcessSystem.exe` - one file containing Python, PyQt6,
pyscard, the extended ATR (SCR3310 V2) library, the Keyence KV client and
all assets. The build also writes a versioned copy
`dist\CardProcessSystem_v<APP_VERSION>.exe` (for example
`CardProcessSystem_v0.9.079.exe`). Copy that single file to the target PC
and run it; no Python installation is needed there. Always launch the newly
built file - older `CardProcessSystem_v*.exe` files in `dist` are previous
releases and do not contain later fixes.

The EXE supports a headless self-check used after each build:

```powershell
$env:QT_QPA_PLATFORM="offscreen"
Start-Process .\dist\CardProcessSystem.exe -ArgumentList "--smoke-test" -Wait -PassThru
```

Regression tests (headless, no hardware needed):

```bash
python -m unittest discover -s tests
```

## Developer workflow (all programmers)

Versioning uses **VX.X.XXX** (`MAJOR.MINOR.REVISION`), e.g. `v0.9.001` in
the window title. The revision is always three zero-padded digits and
increments for routine changes; bump `MINOR`/`MAJOR` only for significant
milestones. `APP_VERSION` in `app/state.py` is the single source of truth.

Before making any change, track the repository state so existing work is
never lost or mixed with a new change:

```bash
git status --short
git diff
git log -5 --oneline
git fetch origin
```

Keep the working tree clean (commit or preserve existing changes first) and
start from the latest `main`. After every change:

1. Update `SPECIFICATION.md` (and README if behaviour/structure changed).
2. Add a matching `CHANGELOG.md` entry.
3. Increment the `XXX` revision in `APP_VERSION`.
4. Rebuild `dist\CardProcessSystem.exe` and run the smoke test.
5. Commit the tracked changes with a clear message and push to `main`.

See **Maintenance** in `SPECIFICATION.md` for the full rules.

## Pages

| Tab | State |
|---|---|
| DEVICES & MODES | Device cards (connect/disconnect), mode selector, PARAMETER editor on the contact reader (ATR reader info/protocol, editable settings, save/load/apply, kept current + defaults) |
| DEVICES TESTING | Module test runs, quick device tests, laser print test, ATR test with APDU script |
| PLC INPUT & OUTPUT | 32 inputs + 32 outputs with named indicators, live polling |
| PLC MANUAL CONTROL | AUTO/MANUAL switch (MR000), 12 output buttons (R200-R211; FLIP SIDE 1/2 need FLIP UP input ON), big-bold transport read/write/jog controls |
| PLC CONTROL | Station strip drawn right-to-left (INFEED = 01 at the right) with live PLC bits: light green = good, light blue = bad, light red = rejection only (last station flashes), black bold station numbers plus current card number per station; COLOR SENSE (LR100) / FLIPPER (LR101) enable toggles; ATR/NFC/laser device wait times (`3001..10000 ms`, above the 3 s NFC bad-result window); BAD result bits turn ON at the device wait-time end in every mode and are cleared only by the PLC itself |
| CONTROLS | File/job settings copied from Card Perso CONTROL: format/data/APDU loading + previews, re-run rejected, output folder, laser columns, chipno digits, EZD/test data, manual card selection, last card completed |
| PRODUCTION LOGS | Production-only PLC handshake/alarm log, concise CONTACT/NFC/LASER per-card logs and colour-coded live output data table (blue = under process, green = finished, red = rejected; all modes; save/auto-save) |

The **LOGS** panel at the bottom of every tab is the verbose main software
debug log: millisecond timestamp, level, category and message, with a live
View dialog (current state banner, level/category/search filters, state
snapshot, copy/save). See `SPECIFICATION.md` §4.5 and §5.7.

## Structure

```
main.py                     entry point (splash -> window)
CardProcessSystem.spec      PyInstaller build spec (single-file EXE)
build.bat                   builds dist\CardProcessSystem.exe
requirements.txt            Python dependencies (PyQt6, pyscard)
SPECIFICATION.md            complete software specification
CHANGELOG.md                version history
assets/
  techware_logo.jpg         splash logo
  app_icon.ico              EXE and window icon
app/
  state.py                  operator selections (mode, speed, machine state) + signals
  debug_log.py              structured log entries, category inference, state snapshot text
  theme.py                  single palette + QSS stylesheet
  resources.py              resolves bundled assets in source and EXE runs
  apdu.py                   APDU manager, script parser and runner
  devices/                  hardware layer, one module per device
    base.py                 Device abstraction (status/log signals)
    plc.py                  PLC CONTROLLER  (Keyence KV Host Link, port 8501)
    laser.py                LASER CONTROLLER (TCP server the laser dials into)
    nfc.py                  NFC READER      (RapidRadio RRHFOEM04 over TCP)
    contact.py              CONTACT READER  (PC/SC via pyscard)
  plc/                      Keyence KV Host Link client library (+ optional bridge routing)
hostlink_bridge/            TEST-branch C++ HOST LINK bridge EXE (CPS 127.0.0.1:2000 -> PLC 8501)
  ui/
    main_window.py          window assembly (composition root)
    splash.py               splash screen + staged startup flow
    tab_bar.py              segmented page tabs
    toolbar.py              INITIALIZE / START / PAUSE / FINAL / RESET + speed
    devices_modes.py        first page: device cards + working modes
    testing.py              devices testing console
    log_panel.py            main software debug log panel + live View dialog
    logs_page.py            production-only logs + live output data
    placeholder.py          pages not implemented yet
    widgets.py              shared small widgets
  extended_atr/             Identiv SCR3310 V2 library (vendored, for future ATR work)
```

## Hardware defaults

| Device | Address | Notes |
|---|---|---|
| PLC CONTROLLER | `192.168.1.1:8501` | This PC connects out (Host Link TCP); with `--plc-bridge`, via `127.0.0.1:2000` HOST LINK C++ bridge instead |
| LASER CONTROLLER | `127.0.0.1`, port `1000` | Laser software connects to this PC |
| NFC READER | `192.168.1.200:9090` | This PC connects out |
| CONTACT READER | any PC/SC reader | Selected from the dropdown |

Connections are automatic: the laser listener starts with the app, the
contact reader attaches itself when detected, the PLC connects at launch to
read the working mode (from `LR0`-`LR5`, tracked online every 400 ms), and
the PLC / NFC reader reconnect after a lost link unless you disconnect them.

## Testing page

- **Module test run** — START TEST performs one exchange per selected module
  every second (PLC device read, NFC inventory, contact ATR) and logs every
  exchange.
- **Quick tests** — NFC scan / beep / reader info, contact reader enumeration,
  PLC read.
- **Laser print test** — sends a value straight to the connected laser
  (manual only, never automatic).
- **ATR test script** — loads an APDU script file (`RST:`/`Q:`/`P:`/`CMD:`
  lines) and runs it against the card after reading the ATR, showing every
  command, response and status word.

## Design

The code follows SOLID: every device implements the `Device` abstraction,
pages depend on signals instead of concrete widgets, and each module owns a
single responsibility (hardware, state, styling, layout).

Extending it:

- **New hardware** → a new `Device` subclass in `app/devices/` (connect on a
  worker thread, report through `status_changed` / `logged`), then add it to
  `app/devices/__init__.py` and to the page that shows it.
- **New page** → a new widget in `app/ui/`, registered in `TAB_TITLES` and the
  page stack in `main_window.py`.
- **New styling** → palette/stylesheet only, in `app/theme.py`.

## Sharing with a contributor

1. On GitHub: repo → **Settings → Collaborators and teams → Add people**
   (needed for a private repo; also lets them push to a public one).
2. They clone and set up:
   ```bash
   git clone https://github.com/vikasraaj/CARD-PROCESS-SYSTEM.git
   cd CARD-PROCESS-SYSTEM
   pip install -r requirements.txt
   python main.py
   ```
3. Workflow:
   ```bash
   git pull
   git checkout -b feature/my-change
   git add -A
   git commit -m "describe the change"
   git push -u origin feature/my-change
   ```
   Then open a Pull Request on GitHub for review before it lands on `main`.

## Git workflow

```bash
git add -A
git commit -m "message"
git push
```
