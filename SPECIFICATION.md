# CARD PROCESS SYSTEM — Software Specification

Version: 0.9.079 · Platform: Windows · Status: first window implemented

This document defines what the software is and how it behaves, for
operators, integrators and developers. Update it (and `CHANGELOG.md`)
whenever the software is upgraded.

---

## 1. Purpose

Operator software for an industrial card personalisation station. One
window drives the machine's devices and shows their state:

- **PLC CONTROLLER** — Keyence KV series PLC (Host Link protocol over TCP)
- **LASER CONTROLLER** — laser marking software (TCP)
- **CONTACT READER** — PC/SC contact smart-card reader (ACR39 or similar)
- **NFC READER** — RapidRadio RRHFOEM04 contactless reader (TCP)

---

## 2. Users and typical workflow

1. Start the application (splash shows, then the main window).
2. In **DEVICES & MODES**, enter the device addresses and press CONNECT
   for each device (or INITIALIZE to connect all).
3. Choose the working mode.
4. Use **DEVICES TESTING** to verify each device before production.
5. Press START when the line is ready; PAUSE / FINAL / RESET control the run.

---

## 3. Hardware interface

### 3.1 Network defaults

| Device | Default address | Direction |
|---|---|---|
| PLC CONTROLLER | `192.168.1.1`, port `8501` | This PC connects out (Host Link TCP) |
| LASER CONTROLLER | `127.0.0.1` shown, port `1000` | Laser software connects in (this PC listens) |
| NFC READER | `192.168.1.200`, port `9090` | This PC connects out |
| CONTACT READER | reader chosen from dropdown | Local PC/SC (USB) |

The laser's IP field is reference-only: it shows the address the laser
software must dial. Only the port matters.

**Optional HOST LINK bridge (TEST branch, v0.9.079):** CPS may route PLC
traffic through the C++ `HostLinkBridge.exe` (`hostlink_bridge/`):
`CPS --TCP 127.0.0.1:2000--> bridge --TCP 192.168.1.1:8501--> PLC`. The
bridge is a transparent serialised Host Link passthrough (CR-terminated
commands, CRLF replies, one PLC transaction at a time, PLC auto-reconnect,
`E7` answer on upstream failure, local `PING`/`STATUS` health commands not
forwarded). Enable with `CardProcessSystem.exe --plc-bridge` or
`CPS_PLC_VIA_BRIDGE=1` (`CPS_PLC_BRIDGE_IP`/`CPS_PLC_BRIDGE_PORT` override
the endpoint); CPS then reports the model as `· via HOST LINK bridge`.
Unset (default) keeps the direct CPS -> PLC connection. Verify without
hardware via `HostLinkBridge.exe --self-test` (fake PLC loopback).

### 3.2 PLC memory map

| Signal | PLC device | Bank bit |
|---|---|---|
| IN 1–16 | `R30000`–`R30015` | Input 1–16 |
| IN 17–32 | `R33000`–`R33015` | Input 17–32 |
| OUT 1–16 | `R30100`–`R30115` | Output 1–16 |
| OUT 17–32 | `R33100`–`R33115` | Output 17–32 |
| Mode lamp 0 | `LR0` | TRANSPORT ONLY MODE |
| PLC errors 1-16 | `R2000`-`R2015` | Error bits, polled every 20 ms (see §6) |
| PLC errors 17-32 | `R2100`-`R2115` | Error bits, polled every 20 ms (see §6) |
| PLC busy bits | `R1200`-`R1208` | FEEDER/DOUBLE/COLOR/ATR/FLIP/ATS/LASER/OUTFEEDER/CENTERING BUSY — defined in `app/plc_busy.py`, silent/not used yet (future work) |
| PLC ready bits | `R1500`-`R1503` | ATR READY / ATS READ / LASER READY / LASER TRIGGER READY - defined in `app/plc_ready.py`, silent/not used yet (future work) |
| PLC result bits | `R1507`-`R1512` | ATR/ATS/LASER RESULT GOOD/BAD - CPS sets these on completion; GOOD pulses ~100 ms, BAD turns ON at the device wait-time end in every mode and is cleared only by the PLC itself (CPS never writes BAD bits OFF) |
| Initialize send | `B02` | Written ON when INITIALIZE is clicked while not initialized |
| Initialized | `R300` | PLC bit ON while initialized; polled every 400 ms |
| Run send | `B03` | START sets ON, PAUSE sets OFF (only when initialized / running) |
| Running | `R400` | PLC bit ON while running; polled every 400 ms |
| Pause flag | `B01` | Reserved pause-flag bit (`PAUSE_FLAG_DEVICE` in `app/run_control.py`); silent/not used yet (future work) |
| Speed pulse | `R1000` | Rising edges counted while running for the cards/hour average (see §4.2) |
| Mode lamp 1 | `LR1` | CONTACT MODE ONLY |
| Mode lamp 2 | `LR2` | NFC MODE ONLY |
| Mode lamp 3 | `LR3` | LASER MODE ONLY |
| Mode lamp 4 | `LR4` | CONTACT + LASER MODE |
| Mode lamp 5 | `LR5` | NFC + LASER MODE |

Mode lamps are one-hot: the selected mode's lamp is ON, the other five are
OFF. They are written when the operator changes the mode. The PLC is the
source of truth when the software opens / the PLC connects: the software
reads `LR0`-`LR5` and adopts that mode, and keeps tracking the lamps online
every 400 ms so changes made on the PLC side update the UI and state.

### 3.3 IO point names

Defined in `app/ui/plc_io.py` (`INPUT_NAMES`, `OUTPUT_NAMES`) and shown on
each indicator tile.

#### Inputs

| Point | Signal | Point | Signal |
|---|---|---|---|
| IN1 | EMERGENCY PB | IN17 | CARD AT LASER |
| IN2 | START PB | IN18 | SPARE |
| IN3 | PAUSE PB | IN19 | SPARE |
| IN4 | FEEDER DOWN | IN20 | OUTFEEDER DOWN |
| IN5 | FEEDER UP | IN21 | OUTFEED UP |
| IN6 | FEEDER VACCUM | IN22 | CARD AT ATR |
| IN7 | CARD PRESENCE AT DOUBLE CARD | IN23 | SPARE |
| IN8 | DOUBLE CARD SENSOR | IN24 | SPARE |
| IN9 | CARD AT COLOR SENSOR | IN25 | SPARE |
| IN10 | COLOR SENSOR | IN26 | SPARE |
| IN11 | SPARE | IN27 | SPARE |
| IN12 | ATR UP | IN28 | SPARE |
| IN13 | ATR DOWN | IN29 | SPARE |
| IN14 | CARD AT FLIP | IN30 | LASER DONE |
| IN15 | FLIP DOWN | IN31 | SPARE |
| IN16 | FLIP UP | IN32 | SPARE |

#### Outputs

| Point | Signal | Point | Signal |
|---|---|---|---|
| OUT1 | SPARE | OUT17 | MAIN AIR |
| OUT2 | SPARE | OUT18 | FEEDER UP DOWN CYLINDER |
| OUT3 | SPARE | OUT19 | FEEDER VACCUM CYLINDER |
| OUT4 | SPARE | OUT20 | FLIP CENTERING |
| OUT5 | SPARE | OUT21 | ATR UP DOWN CYLINDER |
| OUT6 | SPARE | OUT22 | CENTERING |
| OUT7 | SPARE | OUT23 | FLIP UP DOWN CYLINDER |
| OUT8 | SPARE | OUT24 | OUTFEEDER UP DOWN CYLINDER |
| OUT9 | SPARE | OUT25 | OUTFEEDER VACCUM CYLINDER |
| OUT10 | SPARE | OUT26 | FLIP SIDE 1 |
| OUT11 | SPARE | OUT27 | FLIP SIDE 2 |
| OUT12 | SPARE | OUT28 | FEEDER BLOWING |
| OUT13 | SPARE | OUT29 | SPARE |
| OUT14 | SPARE | OUT30 | SPARE |
| OUT15 | SPARE | OUT31 | SPARE |
| OUT16 | SPARE | OUT32 | SPARE |

---

## 4. User interface

### 4.1 Window layout (top to bottom)

1. **Tab bar** — DEVICES & MODES, DEVICES TESTING, PLC INPUT & OUTPUT,
   PLC MANUAL CONTROL, PLC CONTROL, CONTROLS, PRODUCTION LOGS
2. **Toolbar** — INITIALIZE, START, PAUSE, FINAL, RESET, SPEED
3. **Page area** — the selected tab
4. **LOGS** — shared main debug log panel, visible on every tab

The window opens maximised and is designed to fit 1366×768 without
clipping. On a smaller logical area (smaller window, or a scaled display
such as 150% on a 1366×768 panel) the PLC INPUT & OUTPUT, PLC MANUAL
CONTROL and PLC CONTROL pages scroll instead of shrinking: they are
wrapped in scroll areas in the main window, keep their minimum size, and
show scrollbars as needed, so controls never overlap or clip. DEVICES &
MODES and DEVICES TESTING already scroll internally.

### 4.2 Machine states and toolbar

| State | Buttons enabled |
|---|---|
| IDLE | INITIALIZE, RESET |
| READY | INITIALIZE, START, FINAL, RESET |
| RUNNING | PAUSE, FINAL |
| PAUSED | START, FINAL, RESET |
| FINISHED | INITIALIZE, RESET |

INITIALIZE connects every configured device, moves the machine to READY,
and sends the start bit `B02` to the PLC (once per request, on a worker
thread — and only while not initialized and the PLC is connected).
The machine is initialized only when the PLC bit `R300` is ON, polled
every 400 ms: the button then reads **INITIALIZED** in green and further
clicks send nothing. While `R300` is OFF (including after an emergency
stop or power cut drops it) the button reads **INITIALIZE** in red and
can be clicked again. The UI never latches initialized optimistically —
a successful `B02` write alone does not turn the button green.

START is clickable only while the machine is initialized (`R300` ON) and
not running (READY/PAUSED). Clicking it sends `B03` ON to the PLC once
(worker thread; nothing sent while uninitialized, already running, a
send is in flight, or disconnected). The machine is **running** only
when `R400` is ON, polled every 400 ms — the machine state follows that
bit, never the click. PAUSE uses the same `B03` bit (sets it OFF) and is
clickable only while running; when `R400` drops, the machine is PAUSED,
PAUSE locks again and START (if still initialized) unlocks.
SPEED shows the measured machine speed in **cards/hour** (0-9999,
shared through the application state). It is measured automatically
while the machine is running — there is no measure button: while
`R400` is ON, `R1000` is polled every 20 ms on a worker thread, rising
edges are timestamped, and SPEED is their trailing 10-second average
(edges × 3600 / 10 s). While not running the speed reads 0 and `R1000`
is not polled. If the machine state is IDLE the speed is always zero:
entering IDLE clears the window and stops polling even if `R400` still
signals running, until the machine leaves IDLE again. A read failure
clears the window (fail-safe 0,
de-duplicated log). Pulses shorter than the poll interval may be missed
on a slow link — the result is the window average.

### 4.3 Working modes

| Mode | Measurement devices |
|---|---|
| TRANSPORT ONLY MODE | — (transport only) |
| CONTACT MODE ONLY | Contact reader |
| NFC MODE ONLY | NFC reader |
| LASER MODE ONLY | Laser |
| CONTACT + LASER MODE | Contact reader + laser |
| NFC + LASER MODE | NFC reader + laser |

Exactly one mode is selected at a time. The default CONTACT + LASER MODE is
only used until the PLC is reached; whenever the software opens and connects
to the PLC, the active mode is read from `LR0`-`LR5` and used instead.

### 4.4 Colour language

| Colour | Meaning |
|---|---|
| Blue | Active, selected, primary/information |
| Green | Connected, OK, signal ON, START |
| Red | Error, failure, disconnect, reset |
| Grey | Neutral, waiting, idle, disabled |

### 4.5 Main software debug log (bottom LOGS panel)

The main log at the bottom of the window is the diagnostic record of the
whole software state, kept in chronological order with millisecond precision:

`[HH:MM:SS.mmm] LEVEL [CATEGORY] Message`

- **Levels** (colour follows the colour language): `STATE` (blue, bold,
  state transitions), `INFO` (blue), `OK` (green), `WARN` (amber), `ERROR`
  (red, bold). Unknown level names fall back to `INFO`.
- **Categories** (fixed-width plain-English tags): `SYSTEM`, `STATE`,
  `MODE`, `DEVICE`, `PLC`, `JOB`, `BELT`, `PROD`, `TEST`, `UI`, `AUTH`,
  `FILES`. Existing `add(level, message)` callers without a category get a
  sensible tag inferred from the message (pure helpers in
  `app/debug_log.py`); `add(level, message, category)` overrides it.
- **State-synchronised entries**: startup snapshot, machine state
  `OLD -> NEW` with mode/initialized/running/pause context, working mode
  changes with active devices, operator speed target and measured-speed
  start/stop, PLC initialization/running/pause transitions, deduplicated
  device connection transitions (`old -> new`), PLC alarm active/cleared,
  card injected/completed/last-card-at-feeder, belt steps with station
  occupancy snapshot, production engine lifecycle (armed/resumed/paused/
  reset, ready edge start, duplicate trigger skip, cycle completion with
  elapsed ms and chip/UID/PNUMBER, poll-error dedupe and recovery), live
  output row recording, save/clear/auto-save file events with path and row
  counts, tab switches, admin login/logout/password changes, and
  device-testing exchanges.

The log stays readable and bounded: the panel keeps the last 2000 entries
(`MAX_ROWS`), shows the entry count plus warning/error counts and the latest
entry preview in its header, and can be collapsed. Buttons in the header:
**State** (writes an on-demand software state snapshot entry), **Save**
(text file with the current state banner), and **View**, which opens the
live System Debug Log dialog with:

- a live **software state banner** refreshed every second (state, mode,
  active devices, PLC init/run/pause, speed, belt stations, job output/
  rejected/last completed counts, active alarms, all device statuses);
- **Level**, **Category** and free-text **search** filters over the history,
  showing `shown / total` entries;
- **Log State Snapshot**, **Copy** (filtered entries + state banner),
  **Save**, confirm-gated **Clear** and **Close**.

Device failures, test actions and production engine diagnostics always
appear in the main log, even when a page shows the same status. Production
records stay in the separate **PRODUCTION LOGS** page (§5.7) and contain
only required production events.

Operator-facing labels, hints, summaries and logs do not show raw PLC
memory addresses/device names (such as `DM10.L`, `MR000`, `R200` or
`R30000`); those remain only in code constants and technical documentation.
The PLC testing field accepts an optional operator-entered address but is
not pre-filled with one.

---

## 5. Pages

### 5.1 DEVICES & MODES

Four device cards in a 2×2 grid, each with address fields and a status:

| Card | Fields | Connection |
|---|---|---|
| PLC CONTROLLER | IP address | Connects out; verifies with the PLC model read |
| LASER CONTROLLER | IP (reference), port | Listens; CONNECTED when the laser dials in |
| CONTACT READER | Reader dropdown + RESCAN | Opens the PC/SC reader |
| NFC READER | IP, port | Connects out; verifies with reader info |

Status values: `○ DISCONNECTED`, `◌ WAITING TO CONNECT`, `● CONNECTED`,
`× ERROR` (details in the log). Card borders follow the status colour.

Below the cards, the six mode buttons.

The CONTACT READER card has a **PARAMETER** button (bottom-right) that
opens an ATR Parameters editor popup, powered by the vendored extended
ATR library (`app/atr_parameters.py`, all reader I/O on worker threads):

The NFC READER card has a matching **PARAMETER** button (bottom-right)
opening an NFC Parameters editor over the existing RRHFOEM04 library
connection (`app/nfc_parameters.py`, never a second TCP session):
read-only reader info on top; editable **RF Power** (100/200 mW),
**auto-inventory** toggles (ISO 15693 / 14443A) and **relays** (1/2 +
auto-off timer) below; **network settings** (IP/subnet/gateway/DNS/
server IP/MAC/ports) are shown read-only — never written from the
popup. Read / Apply (then read-back) / Beep Test / Close. The dialog
is centred on the window and its content scrolls when needed.
TCP-info replies without the NetBIOS name field (34/35 bytes) are
accepted. The auto-inventory status byte is decoded into the two
checkboxes (bit0 = ISO 15693, bit1 = ISO 14443A; raw hex in tooltip).

- Read-only card facts: **ATR READER INFO** (hex) and **CARD SUPPORTED
  PROTOCOL** (protocols parsed from the card ATR's TD interface bytes,
  e.g. "T0" or "T0, T1"). The selectable **ATR READER CURRENT
  PROTOCOL** (T0/T1) lives under READER PARAMETERS: Apply renegotiates
  the existing connection at the chosen protocol (rebuilding it at the
  previous negotiation if the card refuses) and verifies by read-back. When the app's main contact
  connection is open, ATR, protocol *and* the escape settings are read
  and written over that existing connection — no second
  `SCardConnect` is attempted (it fails while the reader is held) —
  falling back to the extended library's own connection only when the
  main one is absent. Busy/no-card failures show short clean text with
  the full message in the field tooltip.
- Editable reader settings: **Reader Mode** (ISO/EMV/SYNCHRONOUS),
  **ATR Current Voltage Level** (5V/3V/1.8V class checkboxes — all three
  can be enabled together; the reader tries each class in its power-up
  sequence until the card answers),
  **ATR Current Frequency** (clock divisor combo) and **ETU** (spin)
  with a live **ATR Baud Speed** preview (clock ÷ ETU).
- Buttons: **Read from Reader** refreshes from the hardware,
  **Apply to Reader** writes only fields changed vs the last actual
  read (stopping at the first failure and rolling back fields already
  changed), then reads back verified actuals; **Restore Defaults**
  loads the factory defaults (ISO, all voltages, 4.8 MHz, ETU 372) into
  the controls; **Save to File…** writes the current parameter set as JSON,
  **Load from File…** fills the controls from such a file (nothing is
  written to the reader until Apply), and **Close**.

Each field fails independently ("Unavailable (…)" / clean no-card text)
instead of failing the whole popup. PC/SC reader enumeration is
serialized through one lock (`app/devices/contact.py`) so concurrent
native calls from refresh/auto-connect/ATR workers cannot race. The
software always keeps the current settings and factory defaults
(`DEFAULT_SETTINGS` in `app/atr_parameters.py`, persisted to
`atr_parameters_store.json`): the popup opens pre-filled with the kept
current set, and successful reads/saves update it.

### 5.2 DEVICES TESTING

Independent of production. Contents:

- **SELECT MODULES TO TEST** — checkboxes for each device + an optional
  PLC test device entry (blank uses the internal default). No raw PLC
  device name is pre-filled or shown in test log commands.
- **START TEST / STOP TEST / RESET LOG** — while running, one exchange per
  selected module every second (PLC device read, NFC inventory, contact
  ATR). Requires the selected devices to be connected.
- **QUICK TEST** — NFC SCAN, NFC BEEP, NFC INFO, CONTACT READERS, PLC READ.
- **LASER PRINT TEST** — sends an operator value to the connected laser
  (manual only, never automatic).
- **EZECAD CONTROL / SEND TO TEST DATA** — makes sure EZCAD is open
  (launches `EzCad2.exe` with the selected `.ezd` if it is not; the window
  is matched by its process name because EZCAD's title is the open file),
  brings it to the front, presses **F1**, waits 1 s, presses **F2**, waits
  **2 s**, then sends the LASER PRINT TEST value to the laser. If the laser
  connection is not up, the value is typed into the EZCAD window instead.
  No keys are sent when EZCAD cannot be opened or focused, and both laser
  buttons are disabled while the sequence runs so it cannot be retriggered.
  Default executable: `EzCad2.exe` under the TECHWARE installation folder
  given for this machine; a browsed executable is remembered.
- **ATR TEST SCRIPT** — LOAD SCRIPT picks an APDU script file, ATR TEST
  reads the card ATR and then executes the script, logging every command,
  response and status word.
- **NFC READER section** (right column) - **NFC INFO** reads the reader
  info, **NFC BEEP** beeps and reports its status, **NFC SCAN** scans for
  a card UID; each action appends a timestamped
  `[HH:MM:SS] COMMAND -> RESPONSE (STATUS)` line to the NFC column's
  EXCHANGE LOG (in order), and its **CLEAR** button empties that log.

APDU script format (one step per line, `#` comments allowed):

```
RST:00E000000C620A82013883023F008A0105
Q:00CA024600
P:%6F01,9000          # status words tolerated for the command above
CMD:80CA00004600
```

`RST` warm reset · `Q` query/GET DATA · `CMD` any other command ·
`P` expected answer / tolerated status words.

### 5.3 PLC INPUT & OUTPUT

- **INPUT / OUTPUT buttons** switch the bank; each bank has 32 points with
  an indicator lamp, index and ON/OFF state.
- The visible bank is polled every 400 ms while the page is on screen and
  the PLC is connected (polling stops when the page is hidden or the window
  minimised).
- Read errors go to the LOGS panel once per distinct message.
- Summary shows `ON x / 32` only; raw PLC device addresses are not shown.

### 5.4 PLC MANUAL CONTROL

Machine mode is the PLC bit `MR000`: **OFF = MANUAL**, **ON = AUTO**. The
AUTO / MANUAL buttons at the top switch it per the operator's choice and
the current mode is shown next to them.

12 buttons for OUT17–OUT28, with the signal name shown over each button.
The manual control bits on the PLC are `R200`–`R211` respectively (the
PLC program drives the real outputs from them):

- A button toggles its bit ON/OFF (written to the PLC on a worker thread;
  newest request per bit wins).
- Button state follows the real PLC bits (polled every 400 ms while the
  page is visible); a bit with a write in flight is not overwritten.
- **ALL OFF** switches all 12 bits off.
- Output buttons and ALL OFF are enabled only when the PLC is connected
  **and** the machine is in MANUAL mode (safety interlock).
- **FLIP SIDE 1** (`OUT26`) and **FLIP SIDE 2** (`OUT27`) have an extra
  safety interlock: they are clickable/enabled only when the PLC is
  connected, the machine is in MANUAL mode **and** the **FLIP UP** input
  (`IN16`) is ON. They are disabled while FLIP UP is OFF or unknown (AUTO
  mode, disconnected, or failed read), and the toggle handler ignores and
  reverts attempts that bypass the interlock. Other outputs and ALL OFF
  are unaffected. The FLIP UP input is polled with the other manual-page
  signals every 400 ms while the page is visible.
- Write failures go to the LOGS panel.

**Transport panel** (under the output buttons):

| Control | PLC device | Behaviour |
|---|---|---|
| ACTUAL POSITION (display) | `DM10.L` | Actual transport position, live **64-bit double** (`DM10-DM13`); large bold readout (`44 px`, weight `900`) |
| OFFSET (editable) + SET | `DM20.L` | Reads the live **64-bit double** offset (`DM20-DM23`) into the field; SET writes the entered value |
| STEP SPEED (editable) | `DM30.L` | Reads the live **64-bit double** speed (`DM30-DM33`) into the field; writes the entered value when it changes |
| JOG - | `R001` | Momentary: ON while held, OFF on release |
| JOG + | `R000` | Momentary: ON while held, OFF on release |
| TRANSPORT HOME | `R010` | 0.4 s pulse |
| STEP | `R012` | 0.4 s pulse |

Transport position, offset and speed are IEEE-754 **64-bit doubles**
occupying four consecutive 16-bit DM words each (low word first). Host Link
transfers each double as two consecutive `.L` (signed 32-bit) values in one
`RDS`/`WRS` request (`RDS DM10.L 2`, `WRS DM20.L 2 <low32> <high32>`),
encoded / decoded in `app/plc/floats.py` (and exposed by the client as
`.DF`). The panel accepts decimal input and shows all three values with
double precision; non-finite values are rejected with a LOGS error.

The OFFSET and STEP SPEED fields follow the live PLC values while the page
is visible. A poll never overwrites a field the operator is editing or a
write in flight; after a write completes or fails the next poll shows the
real PLC value again. The transport panel captions omit raw PLC device
names (`ACTUAL POSITION`, `OFFSET`, `STEP SPEED`).

Transport controls follow the same interlock (PLC connected + MANUAL
mode).

The transport section is laid out as three equal-width columns with a
consistent structure: the `ACTUAL POSITION`, `OFFSET` and `STEP SPEED`
captions use the same style, baseline and placement above their controls.
The position readout, offset/speed fields and SET button share the same
height and vertical alignment, values are centred, and the JOG / HOME /
STEP buttons use that same height. Typography is large and bold for manual
operation, defined only in `app/theme.py` under the `TransportPanel`
class: the `TRANSPORT` title and all action buttons are `18 px`/`900`,
captions are `14 px`/`800`, the position readout is `44 px`/`900`, and the
OFFSET and STEP SPEED fields are `22 px`/`800`.

### 5.5 PLC CONTROL

A compact card-transport overview: 12 station boxes, each lighting itself
from its live PLC bits, and a legend:

| State | Box | Meaning |
|---|---|---|
| idle | neutral white | neither bit ON |
| good | light green | good bit ON (bad bit OFF) |
| bad | light blue | bad bit ON (stations 01-10) |
| rejection | light red (solid) | bad bit ON (station 11, before last) |
| final rejection | light red flashing to white | bad bit ON (station 12, last) |

All station colours are light, and the station number inside every box is
**black, bold** (`13 px`, weight `900`) in every state. **Red means
rejection only**: it is used solely by the two rejection-buffer stations
(11 solid, 12 flashing) when their bad bit is ON; no other station ever
turns red, and rejection is not treated as a separate colour category for
any other purpose. The legend swatches use the same light colours.

Station **n** (1..12) has its good bit at `R1000 + (n - 1)` and its bad bit
at `R1100 + (n - 1)`, i.e. the good bank is `R1000-R1011` and the bad bank
is `R1100-R1111`. Both banks are polled every 400 ms on a worker thread
while the page is visible and the PLC is connected. If both bits are ON
for a station, bad takes priority. On PLC disconnect or a failed read all
stations return to idle; a read failure is logged once per distinct error.
The last station flashes between light red and white at 450 ms intervals while its bad bit is ON.

Each main-belt station box (01-10) also shows the current card number at
that station below the station number (`#123`, or `—` when the station is
empty).  Card numbers are injected at the DOUBLE CARD station (position
02) when that station reports a GOOD card (station 02 good bit `R1001`
ON): only a good card at DOUBLE CARD receives the next number, keeping
the process sequence clean.  Numbers start from the configured first card
and increment by one for each good card; they shift one station at a time
on each 80 mm belt step.  Loading a data file restarts numbering at #1;
manually setting LAST CARD COMPLETED to #N restarts numbering at #(N + 1).
Numbering runs in every production mode.  Rejection routing is managed by
the PLC, so rejection-buffer stations 11-12 do not carry CPS card numbers
and show `—`.

Hovering a station shows `STATION nn · NAME` as a tooltip.

Station numbering follows the machine flow (**01 = INFEEDER**), and the
strip is drawn in the physical direction: the machine runs **right to
left**, so INFEEDER (01) is the rightmost box and REJECTION BUFFER (12)
the leftmost. Names, right to left: INFEEDER, DOUBLE CARD, COLOR SENSE,
ATR, FLIPPER, BUFFER, NFC, LASER, BUFFER, OUTFEEDER, REJECTION BUFFER,
REJECTION BUFFER.

States can also be set through `PlcControlPage.set_station_state(index,
state)` and `reset_stations()` for manual/test overrides.

Below the strip, an **ENABLES** panel has two toggle buttons, polled with
the strip every 400 ms and written on a worker thread (newest write per
bit wins; a write in flight is not overwritten by a poll, and a failed
write reverts the button to the last PLC-reported state):

| Button | PLC device | Behaviour |
|---|---|---|
| COLOR SENSE · ON/OFF | `LR100` | Toggle writes the bit ON/OFF |
| FLIPPER · ON/OFF | `LR101` | Toggle writes the bit ON/OFF |

Button text/state always follows the real PLC bits. The buttons are
enabled only while the PLC is connected and enable bits have been read;
on disconnect or a failed read they lock.

Below the enables, a **DEVICE WAIT TIMES** panel edits the ATR wait,
NFC (ATS) wait and laser timeout in milliseconds:

| Field | PLC register | Format |
|---|---|---|
| ATR wait | `DM50.D` | 32-bit integer, 1 ms units |
| NFC (ATS) wait | `DM52.D` | 32-bit integer, 1 ms units |
| LASER timeout | `DM54.D` | 32-bit integer, 1 ms units |

Each `.D` value occupies two consecutive DM words, so the registers are
spaced two words apart. All three wait times must be **strictly greater
than the 3-second NFC BAD-result blocking window**, because the PLC waits
for the result bit within this time and the CPS withholds an NFC BAD
result for the full 3 seconds. The editable range is therefore
`3001..10000 ms`, with a default of `5000 ms`. Wait times are polled live
from the PLC and written on a worker thread; values below the minimum are
raised to the safe minimum in the UI and written back once, and failed
writes revert to the last PLC-reported value and log without exposing raw
PLC addresses.

The production engine reads each active device's wait time from its wait
register at the ready edge (worker thread), clamps values into
`3001..10000 ms`, and uses `5000 ms` as the fallback if the read fails.
That wait-time deadline (measured from the ready edge) is when a BAD
result bit for the device is turned ON: ATR uses `DM50.D`, NFC/ATS uses
`DM52.D` and laser uses `DM54.D`.

### 5.6 CONTROLS

Job/file settings copied from the Card Perso System CONTROL window
(red-box panel), implemented in `app/ui/controls.py`: LOAD FORMAT FILE
and LOAD DATA FILE (with table previews), RE-RUN REJECTED CARDS
(the checkbox arms the rejection-file chooser; choosing a rejection file
loads it as the data file – numbering restarts at card #1 for its rows in
file order – and unticking restores the previously loaded data file; the
rejection file is not persisted as the job data file), LOAD APDU SCRIPT (validated
with the existing `app/apdu.py` loader, text preview), OUTPUT FOLDER,
LASER COLUMNS (demand vs available columns), CHIPNO DIGITS (start +
length window sent to the laser), SELECT EZD + test-data field,
MANUAL CARD SELECTION (confirm-gated toggle, SELECT ROWS checkbox
dialog over the data rows excluding the header, PREVIEW in PLC batch
order, count), and LAST CARD COMPLETED (confirm-gated setter; text
follows the source rules, including "all cards done"). Settings are held
on the page and exposed as properties for the production engine. The
page scrolls on small displays like the other PLC pages.

**Rejection file serial metadata:** a saved rejection file starts with a
`SERIAL_NO` metadata column holding each card's original 1-based data-row
serial number (header excluded), followed by the original data row. The
job header follows the `SERIAL_NO` name when present; a headerless job
writes a `SERIAL_NO`-only first line. Rows are emitted in serial-number
order. Loading a rejection file (RE-RUN REJECTED CARDS or LOAD DATA FILE)
recognises and strips the `SERIAL_NO` column and keeps the original
serials attached to the rows, so output/rejection tracking still reports
the true original data row even though the re-run cards are numbered from
card #1. Headerless rejection files restore as headerless data files, and
invalid/non-positive serial values are refused with a clear error.

**Manual selected-row feeder pattern:** while MANUAL CARD SELECTION is ON,
card #N maps to the N-th selected data row (rows selected from the data
rows, header excluded). The active job total becomes the number of
selected rows (feeder auto-empty and LIVE OUTPUT `Cards: done / total`
follow it), the LIVE OUTPUT `#` column shows each selected card's original
serial, card-injection logs report the mapped serial, and rejection
output keeps those original serials. The SELECT ROWS dialog shows an
`S.No` column with the original serial for each data row; PREVIEW shows
the selected rows in the feeder order (card #1 first). With manual
selection OFF, the full data file order and row count apply.

### 5.7 PRODUCTION LOGS

Production-only record page (`app/ui/logs_page.py`), separated from the
verbose main debug log (§4.5) so production history stays concise and
auditable. It shows:

- **PLC EXCHANGE LOG** (TIME / INPUT → RESULT, colour-coded, confirm-gated
  Clear): only required machine handshake transitions (INITIALIZING,
  INITIALIZED, RUNNING, PAUSED, EMPTY MACHINE) and PLC alarm raised/
  cleared edges.
- **CONTACT / NFC / LASER device logs** (tab buttons switch the view, copy
  and confirm-gated Clear): one concise line per produced card, e.g.
  `Card #7 · CHIP N10050041R -> GOOD`, `Card #3 · UID 04A1B2C3 -> GOOD`,
  `Card #2 · PNUMBER P1002 -> GOOD`; failures show `Card #N -> BAD`.
  Device-testing exchanges are **never** mirrored here — they appear only
  in the main debug log and the DEVICES TESTING page. Each device log
  keeps the last 2000 lines.
- **LIVE OUTPUT DATA** (# / SINo / CardSINo / ChipNo) with a
  `Cards: done / total` counter.

Rows are fed via the page's `add_plc_exchange` / `add_plc_input` /
`add_laser_transaction` / `add_output_row` APIs; the main window routes PLC
alarm edges, machine handshake transitions and production card results
into it. Save Logs / Save Output / Save Reject / Save All, auto-save on
close, and clears emit a concise `log_message` entry into the main debug
log with the file path and row count.

**Live output row lifecycle and colours (all working modes):** every card
injected at DOUBLE CARD gets one LIVE OUTPUT DATA row immediately
(`#`, `SINo`, `CardSINo`, `ChipNo`), and its colour tracks production:

- **Blue (under process):** the card is still being processed. A row starts
  blue at injection and stays blue until every active device for the
  captured working mode has finished (or, in TRANSPORT ONLY MODE, until the
  card exits at the outfeeder).
- **Red (rejected):** the row matches the rejection rules in
  `app/rejection.py` (a device reported BAD, the outfeeder reported BAD, or
  the card entered production but produced no processed output data). A BAD
  device result turns the row red immediately; it never returns to blue.
- **Green (finished):** all active devices for the mode finished with GOOD
  results, or the card left production without being rejected.

Required devices per mode: CONTACT MODE ONLY -> ATR; NFC MODE ONLY -> NFC;
LASER MODE ONLY -> laser; CONTACT + LASER MODE -> ATR + laser; NFC + LASER
MODE -> NFC + laser; TRANSPORT ONLY MODE -> none. Rows are keyed by card
number so a card never gets two rows, and `#` uses manual-selection
original serials as before. The colour rules live in `app/live_output.py`
and are applied by `LogsPage` using the palette in `app/theme.py`.

At card injection the initial row cells come from the loaded data file:
`SINo` = belt sequence number; in CONTACT/NFC/combined/TRANSPORT modes
`CardSINo` = the data row's `CARDNO`; in LASER MODE ONLY `CardSINo` = the
data row's `PNUMBER` and `ChipNo` = `CARDNO`. For CONTACT/NFC and combined
modes `ChipNo` is filled when the ATR/NFC result arrives (`-` until then):
the NFC UID, or the ATR chip number (response data of the first `Q` (GET
DATA) step that returns data, with trailing `00`/`FF` padding removed,
rendered as uppercase contiguous hex). The script stops at the first
failing step (a failed `RST` is tolerated); a failed script sets ATR BAD and
records no chip number. With no APDU script loaded, the station checks the
ATR only and logs a warning once. In LASER MODE ONLY the row is completed
when the laser cycle finishes at station 08.

In **CONTACT + LASER MODE** and **NFC + LASER MODE** the laser sends the
data row's **PNUMBER** (plain text) at station 08; the laser result updates
the same live row's colour (green only after both devices finish GOOD, red
if either device reports BAD). The laser never receives the card number or
the chip number. In LASER MODE ONLY, CONTACT + LASER and NFC + LASER, the
data file supplies `PNUMBER` and `CARDNO`. The laser fires when the laser
is ready and the laser trigger (`R1503`) is ON (rising edge of both
together); the laser result is GOOD only when the send succeeds, and BAD
(nothing sent) when the card has no data row or the laser is not connected.

Loading a new data file clears the live output rows and sets the counter
total to the number of card data rows (or the selected-row pattern count).
A card that enters production but never produces processed output data
still counts as `NOT PROCESSED` in the rejection rules; in TRANSPORT ONLY
MODE reaching the outfeeder completes the row and marks it processed.

Card numbers and job data are read on the poll that sees the ready edge, so
each result is recorded against the card that triggered the device even if
the belt moves on while it works.

Each device runs at most once per card: a device is skipped for a card that
already has a result for that device, or whose cycle is still in progress.
PAUSE keeps this state; only a new run from IDLE or READY starts with a clean
edge memory. So a ready bit still ON after RESUME never marks a card twice.

Belt movement is taken from `DM10.DF`. A change of more than 11 stations in one
poll is treated as a counter reset or a bad read: the cards keep their stations
and the operator sees a warning, instead of every card being moved off the belt.

A manual LAST CARD COMPLETED of N removes the LIVE OUTPUT rows above N and
clears the results of the previous numbering, so re-run cards start clean.
With a manual card selection, card #N maps to the N-th selected data row:
the `#` column of LIVE OUTPUT shows that row's original serial, the active
total/auto-empty follows the number of selected rows, and rejection output
uses the same original serial. The selection applies only while manual
selection is ON; with it OFF the full data file order applies.

The device-test ATR script and the production ATR run share the contact-card
lock, so the two never talk to the card at the same time.

Result-bit timing (all working modes): a GOOD result bit is pulsed ON for
~100 ms, then OFF immediately. A BAD result is recorded against the card
when the device cycle completes, but its result bit is turned ON when the
device wait time ends (measured from the ready edge using that device's
wait register: ATR `DM50.D`, NFC `DM52.D`, laser `DM54.D`). If the cycle
finishes after the wait time has already ended, the BAD bit is turned ON
immediately on completion. Once ON, the BAD bit stays ON until the PLC
itself turns the bit OFF: CPS never writes a BAD result bit OFF, neither on
belt moves nor when a later GOOD result for the same device is written, and
it never re-asserts a BAD bit periodically, so a PLC clear stays OFF.
Belt movement does not cancel a pending BAD assertion, so the bit still
turns ON at the wait-time deadline even if the belt steps first. Only an
IDLE/READY reset, a new cycle for the same device, PLC disconnect or
shutdown before the deadline cancels a pending BAD bit. Writing a new BAD
result sets the bit ON again; a new GOOD result only pulses the GOOD bit.
Result-bit writes and pending deadlines are serialised by the same lock, and
all PLC I/O and wait-time sleeping stay off the GUI thread.

NFC scan timing: an NFC BAD result bit (`R1510`) is asserted only at the
NFC wait-time end (minimum `3001 ms`), which also covers the full 3 s scan
window whether the reader call blocked until timeout or returned an error
early; a successful UID scan reports GOOD immediately. The device wait times
in `DM50.D` (ATR), `DM52.D` (NFC/ATS) and `DM54.D` (laser) must remain
strictly greater than this 3 s blocking window (`3001..10000 ms` in the UI,
default `5000 ms`).

### 5.8 Placeholder pages

PRODUCTION shows a consistent "will be implemented" panel until built.

---

## 6. Device behaviour

| Device | States | Notes |
|---|---|---|
| PLC | disconnected → waiting → connected/error | Background thread; keyence_kv client kept for reads/writes |
| Laser | disconnected → waiting (listening) → connected | Returns to waiting when the laser client drops |
| NFC | disconnected → waiting → connected/error | TCP via the vendored RRHFOEM04 library (`app/rrhfoem04.py`); errors are logged |
| Contact | disconnected → waiting → connected/error | "Reader ready · no card" counts as connected |

Connection attempts and all hardware I/O run on worker threads; the UI
thread is never blocked. Errors always surface in the LOGS panel.
Failed connect attempts close their half-open socket so auto-retry cannot
pile up orphan connections, and replacing a live connection closes the old
one. Poll results that race with a disconnect are discarded, and a failed
read marks that page's indications unknown (manual outputs lock until a
good read). A failed write to a momentary PLC device (jog/home/step)
queues one safety OFF retry, and a jog held across a lost link is driven
OFF when the link returns, so momentary bits cannot stick ON. NFC and
contact command failures record `io_error`, distinguishing a dead link
from "no card"; DEVICES TESTING reports those as ERROR rows.

### PLC error polling (`app/plc_errors.py`)

The 32 PLC error bits — `R2000`-`R2015` (FEEDER DOWN ERROR, FEEDER UP
ERROR, …, OUTFEEDER DOWN ERROR) and `R2100`-`R2115` (OUTFEEDER UP ERROR,
SERVO ERROR, SPARE ERROR 1-8, ATR WAIT OUT ERROR, ATS RESPONSE WAIT
ERROR, LASER WAIT RESPONSE ERROR, SPARE ERROR 9-11; full name/address
table in `ERROR_BITS`) — are polled every **20 ms** on a worker thread,
one request per bank, whenever the PLC is connected. Only rising edges
are reported as ERROR log entries and recorded in the error popup (red
arrow); a cleared error logs OK. A bit that stays ON is reported once —
not every poll — and disconnect/reconnect does not re-report errors
that are still ON. A failed read logs once per distinct message. If a
read overruns the 20 ms tick, further ticks are skipped until it
finishes, so polls never pile up behind a slow link.

### PLC client library (`app/plc/`)

Host Link has no native floating-point format, but the client accepts
pseudo-suffixes on ordinary word devices (DM, EM, FM, ...):

| Suffix | Meaning | Words | Wire transfer |
|---|---|---|---|
| `.F` | 32-bit IEEE-754 float | 2 | one signed 32-bit `.L` field |
| `.DF` | 64-bit IEEE-754 double | 4 | two consecutive `.L` fields, low 32 bits first |

- `read("DM10.F")` uses `RD DM10.L`; `read("DM10.DF")` uses
  `RDS DM10.L 2`; both return a Python `float`.
- `write("DM20.F", 1.5)` uses `WR DM20.L <bits>`;
  `write("DM20.DF", 1.5)` uses `WRS DM20.L 2 <low32> <high32>`.
- `read_many` / `write_many` pack consecutive floats into one `RDS` /
  `WRS` request with one `.L` field per `.F` and two per `.DF`.
- Word monitor tables register `.F` / `.DF` devices as raw `.L` slots and
  decode them back to floats on read.
- `.F` / `.DF` are rejected on bit, timer/counter and unit-buffer paths,
  and on values that are non-numeric, non-finite or out of range.

### Extended ATR library — SCR3310 V2 (`app/extended_atr/`)

The Identiv SCR3310 V2 contact-reader library (v1.0.0, built on pyscard)
is vendored in `app/extended_atr/` for future ATR work: `reader.py`
(`SCR3310V2Reader`), `transport.py`, `models.py`, `constants.py`,
`exceptions.py`, `cli.py`. Typical ATR-facing API:

```python
from app.extended_atr import SCR3310V2Reader

reader = SCR3310V2Reader()
reader.connect(direct=False)          # powers up the inserted card
atr = reader.get_atr()                # bytes
resp = reader.transmit_apdu([0x00, 0xA4, 0x04, 0x00, 0x00])
info = reader.get_info_extended()     # firmware, serial, protocol support
reader.close()
```

Notes: its CCID escape commands need `EscapeCommandEnable=1` in the
Windows registry for `VID_04E6&PID_5116` (see `app/extended_atr/README.md`);
standard ATR/APDU paths do not. It is **not yet wired into the live
CONTACT READER path** (`app/devices/contact.py` still uses pyscard
directly) — integration is future work. It is bundled into the EXE via
PyInstaller hidden imports. (Its upstream tests folder was removed at the
operator's request in v0.9.009.)

### Automatic connection (`app/auto_connect.py`)

- **LASER CONTROLLER** listens from launch and stays in WAITING TO CONNECT;
  an explicit DISCONNECT stops it.
- **CONTACT READER** connects itself as soon as a PC/SC reader is detected.
- **PLC CONTROLLER** connects at launch (default address) so the working
  mode can always be read from `LR0`-`LR5`, and reconnects after a lost link
  while the operator did not disconnect it. A lost link is reported as
  ERROR ("Connection lost — reconnecting…"), never WAITING, so the
  supervisor retries it. PLC DISCONNECT closes the client on a worker
  thread so it cannot freeze the window behind an in-flight read.
- **NFC READER** connects at launch (default address) and reconnects
  after a lost link the same way, as long as the operator did not
  disconnect it. Connect probes both CRC byte orders (MSB-first SDK
  style, then LSB-first PDF style) and remembers the one the reader
  answers with; framing is strict length-prefixed with CRC and
  command-echo validation from the library.
- **CONTACT READER** reader enumeration runs off the GUI thread, and
  DISCONNECT cancels an in-flight connect so a slow open cannot resurrect
  a disconnected reader.
- **LASER CONTROLLER** print-test sends run on a worker thread and go only
  to the most recently connected client; a bind ERROR is retried quietly
  (de-duplicated log) once the port frees up.
- Manual DISCONNECT always wins: it disarms the automatic retry.
- **Working mode tracking:** reading `LR0`-`LR5` runs on worker threads,
  never on the GUI thread. Polling pauses while a mode write is in flight;
  a failed write re-reads the real PLC state. Invalid (not one-hot) lamp
  states are logged and leave the current mode unchanged.

---

## 7. Startup

1. Splash with the Techware logo, title, progress bar and status text.
2. Staged startup: loading resources → preparing devices → building the
   interface → ready (minimum 1.1 s so it is readable).
3. Main window opens maximised.

---

## 8. Configuration

All defaults live in the source (no config file yet):

| Value | Location |
|---|---|
| PLC IP / port | `app/devices/plc.py` (`PLC_DEFAULT_IP`, `PLC_DEFAULT_PORT`) |
| NFC IP / port | `app/devices/nfc.py` |
| Laser port | `app/devices/laser.py` |
| PLC IO map, poll rate | `app/ui/plc_io.py` |
| Mode → LR lamp map, mode poll rate | `app/mode_lamps.py` |
| Colours, fonts, borders | `app/theme.py` |

---

## 9. Build and deployment

```powershell
build.bat        # -> dist\CardProcessSystem.exe
                 #    + dist\CardProcessSystem_v<APP_VERSION>.exe
```

The EXE is a single file (Python, PyQt6, pyscard, extended ATR library,
Keyence client and assets bundled). The PyInstaller spec always writes the
stable name `dist\CardProcessSystem.exe`; `build.bat` copies it to the
versioned name from `APP_VERSION` as well, so older versioned EXEs in
`dist` remain untouched and must not be confused with the current build.
Deploy by copying the newly built file to the target PC.

Self-check after a build:

```powershell
$env:QT_QPA_PLATFORM="offscreen"
Start-Process .\dist\CardProcessSystem.exe -ArgumentList "--smoke-test" -Wait -PassThru
```

Exit code 0 means the splash, the window and the bundled assets rendered.

---

## 10. Architecture

```
app/
  state.py          operator selections + Qt signals (mode, speed, machine state)
  theme.py          palette and QSS (single styling source)
  resources.py      bundled-asset paths for source and EXE runs
  apdu.py           APDU manager, script parser, script runner
  plc_errors.py     20 ms polling of PLC error bits R2000-R2015 / R2100-R2115
  rrhfoem04.py      vendored RapidRadio RRHFOEM04 TCP client library (NFC)
  plc_busy.py       PLC busy-bit definitions R1200-R1208 (silent, future use)
  plc_ready.py      PLC ready-bit definitions R1500-R1503 (silent, future use)
  plc_results.py    PLC result-bit definitions R1507-R1512 (silent, future use)
  initialize.py     INITIALIZE handshake: send B02, poll R300 every 400 ms
  run_control.py    START/PAUSE handshake: send B03, poll R400 every 400 ms
  speed_measure.py  machine speed while running: R1000 edges -> cards/hour average
  devices/          hardware layer: Device abstraction + one module per device
  extended_atr/     vendored Identiv SCR3310 V2 library (future ATR work; see §6)
  plc/              Keyence KV Host Link client library (`.F` / `.DF` float formats)
  ui/               window, pages and widgets
```

Design rules (SOLID):

- Each device implements the `Device` abstraction; the UI only depends on
  its signals.
- Widgets own one job each; the main window assembles them (composition
  root).
- Hardware I/O never runs on the GUI thread.
- Styling lives only in `app/theme.py`.

---

## 11. Extending

- **New hardware:** subclass `Device` in `app/devices/`, export it from
  `app/devices/__init__.py`, add it to the page(s) that use it.
- **New page:** a widget in `app/ui/`, registered in `TAB_TITLES` and the
  stack in `main_window.py`.
- **New PLC signals:** update the memory map here (section 3.2) and the
  constants in `plc_io.py` / `mode_lamps.py`.

---

## 12. Maintenance

### 12.1 Versioning (`VX.X.XXX`)

Application versions use `X.X.XXX` (`MAJOR.MINOR.REVISION`), shown with a
leading `v` in the window title and startup log (for example `v0.9.001`).

- The revision (`XXX`) is **always three zero-padded digits** (`000`-`999`).
- Routine changes (features, fixes, docs, UI tweaks) increment only the
  revision by one: `0.9.001` -> `0.9.002`. This slows down version-number
  churn.
- Increment `MINOR` only for a planned milestone release, resetting the
  revision to `000` (e.g. `0.9.005` -> `0.10.000`).
- Increment `MAJOR` only for a major/incompatible release, resetting minor
  and revision to `000` (e.g. `1.0.000`).
- `APP_VERSION` in `app/state.py` is the single source of truth (no `v`
  prefix in the constant). `README.md`, `SPECIFICATION.md` and
  `CHANGELOG.md` must show the same version.
- `app/plc/__init__.py` (`__version__`) is the vendored PLC client
  library's own API version, not the application version.

### 12.2 Before starting any change (all programmers)

Always inspect and track the repository before editing:

1. Check the working tree and existing changes:
   `git status --short`, `git diff`, `git log -5 --oneline`.
2. Fetch and confirm the starting point: `git fetch origin`.
3. Never overwrite or bury uncommitted work from another change; commit,
   stash or split it first so each change stays isolated and reviewable.
4. Keep the repository clean of generated/build output (`dist/`, `build/`
   are ignored); only tracked source and documentation changes are committed.

### 12.3 Every upgrade/change

1. Update this specification for changed behaviour, addresses or workflow.
2. Add a `CHANGELOG.md` entry under the new version.
3. Increment the `APP_VERSION` revision in `app/state.py` (`VX.X.XXX` form).
4. Rebuild the EXE and run the smoke test (exit code 0).
5. Commit all tracked changes with a clear message and push to `main`.
