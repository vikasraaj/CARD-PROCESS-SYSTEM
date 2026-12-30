# Changelog

All notable changes to this software are recorded here, newest first.
The format follows [Keep a Changelog](https://keepachangelog.com/).
Application versions use **VX.X.XXX** (`MAJOR.MINOR.REVISION`): the
revision is always three zero-padded digits (`0.9.001`). Routine changes
increment only the revision (`0.9.001` -> `0.9.002`); minor/major numbers
change only for significant milestones. See the maintenance section of
`SPECIFICATION.md`. Releases before `0.9.001` used the historical unpadded
form (`0.8.0`, `0.9.0`).

## [Unreleased]

## [0.9.079] - 2026-12-31

### Added (TEST branch experiment)

- **HOST LINK C++ bridge (`hostlink_bridge/`, branch `TEST`):** optional
  topology `CPS --TCP 127.0.0.1:2000--> HostLinkBridge.exe --TCP
  192.168.1.1:8501--> KV X310 PLC`. The C++ EXE is a transparent,
  serialised Host Link passthrough (CR-terminated commands, CRLF replies,
  one PLC transaction at a time, auto-reconnect to the PLC, `E7` reply on
  upstream failure, local `PING`/`STATUS` health commands). Build with
  `hostlink_bridge/build.bat`; `HostLinkBridge.exe --self-test` verifies
  loopback forwarding against a fake PLC with no hardware.
- **CPS bridge routing (`app/plc/bridge.py`, `--plc-bridge`):** with
  `--plc-bridge` or `CPS_PLC_VIA_BRIDGE=1`, `PlcController` connects to
  the bridge at `127.0.0.1:2000` (overridable via
  `CPS_PLC_BRIDGE_IP`/`CPS_PLC_BRIDGE_PORT`) instead of the PLC directly
  and reports the model as `· via HOST LINK bridge`. Default (flag unset)
  is unchanged direct CPS -> PLC.
- Unit coverage for bridge endpoint resolution and a live integration
  test against the compiled EXE (skipped when the EXE is not built).

### Fixed

- Flaky combined-mode BAD wait-time test: its 120 ms deadline could
  legitimately expire before the laser cycle traced; the test now uses a
  generous wait time and asserts the ATR bit is still OFF right after the
  ATR result.

## [0.9.078] - 2026-12-30

### Fixed

- **BAD result bits now turn ON when the device wait time elapses in every
  working mode:** belt movement no longer cancels a pending wait-time BAD
  assertion, so a BAD ATR/NFC/laser result still turns its bit ON at the
  device wait-time end even if the belt steps first (the deadline is
  measured from the ready edge using `DM50.D`/`DM52.D`/`DM54.D`, clamped to
  `3001..10000 ms`, default `5000 ms`; if the cycle finishes after the
  deadline it asserts immediately).
- **PLC owns turning BAD result bits OFF:** CPS no longer writes BAD bits
  OFF on belt moves or when a later GOOD result is written. Once CPS turns
  a BAD bit ON, only the PLC clears it. GOOD bits still pulse ON for ~100 ms
  then OFF, and an IDLE/READY reset, a new cycle for the same device, PLC
  disconnect or shutdown before the deadline still cancels a pending BAD
  assertion.
- Updated unit coverage for BAD wait-time assertion across ATR/NFC/laser
  modes, belt movement before/after the deadline not cancelling or clearing
  BAD bits, and no CPS writes of BAD bits OFF.

## [0.9.077] - 2026-12-30

### Added

- **Colour-coded LIVE OUTPUT DATA rows in all working modes:** every card
  injected at DOUBLE CARD now gets its live output row immediately and the
  row colour tracks production: **blue** while the card is under process,
  **red** when the card matches the rejection rules (a device/outfeeder
  BAD, or no processed output data), and **green** once all active devices
  for the captured mode finished GOOD (or the card exited without being
  rejected). CONTACT + LASER and NFC + LASER stay blue after the first
  device result until the laser result arrives; single-device modes turn
  green/red on their device result; TRANSPORT ONLY completes at the
  outfeeder. Rules are isolated in `app/live_output.py`; row colours come
  from `app/theme.py`.
- The row starts with data-file-derived `CardSINo`/`ChipNo` values and is
  updated as ATR/NFC chip data arrives; laser and combined modes update the
  same row instead of creating duplicates. Rejection tracking still treats
  a card with no processed output data as `NOT PROCESSED`, and loaded data
  files / manual LAST CARD COMPLETED reset row state consistently.
- Added unit coverage for live row state rules in every mode, row
  colour/update behaviour in `LogsPage`, and the main-window row lifecycle
  flow in each working mode.

### Tests

- Updated existing APDU chip-number and Save Logs test assertions to match
  the current main-branch hex chip decoding and Save Logs wording.

## [0.9.076] - 2026-12-30

### Changed

- **BAD result bits turn ON at the device wait-time end (all modes):**
  ATR BAD (`R1508`), NFC BAD (`R1510`) and Laser BAD (`R1512`) are no
  longer asserted immediately on an early failure. The engine records the
  result and logs the cycle immediately, then turns the BAD result bit ON
  when the device wait time ends, measured from the ready edge using the
  device's wait register (`DM50.D` ATR, `DM52.D` NFC, `DM54.D` laser;
  clamped to `3001..10000 ms`, default `5000 ms` on read failure). If the
  cycle finishes after the wait time has already ended, the BAD bit is
  turned ON immediately. Once ON, the bit stays latched until the belt
  moves or the PLC clears it itself, as in v0.9.075; GOOD bits still pulse
  for ~100 ms.
- A belt move, IDLE/READY reset, new cycle for the same device, PLC
  disconnect or shutdown before the deadline cancels a pending BAD bit so
  it is not asserted for an old belt position. The wait-time watchdog runs
  on a worker thread and never blocks the GUI.
- Added unit coverage for wait-time BAD assertion on ATR/NFC/laser,
  already-expired wait-time immediate assertion, cancellation before wait
  end, wait-register clamping/fallback and per-device register reads.

## [0.9.075] - 2026-12-30

### Changed

- **BAD result bits latch until the belt moves (all modes):** ATR BAD
  (`R1508`), NFC BAD (`R1510`) and Laser BAD (`R1512`) are now set ON and
  left ON instead of being pulsed OFF after ~100 ms. The engine writes the
  latched BAD bit(s) OFF on a worker thread when the belt steps, and never
  re-asserts a bit the PLC cleared itself. GOOD result bits still pulse ON
  for ~100 ms then OFF. A new GOOD result for the same device clears any
  stale latched BAD bit first to preserve good/bad mutual exclusion.
- Added unit coverage for BAD latching, belt-move clearing, all-device and
  multi-device clears, and GOOD pulse behavior.

## [0.9.074] - 2026-12-30

### Added

- **Serial number in rejection files:** saved rejection files now start
  with a `SERIAL_NO` metadata column carrying each rejected card's
  original 1-based data-row serial number (header excluded). Rows are
  written in serial order with the job header after `SERIAL_NO` (or a
  `SERIAL_NO`-only first line for headerless jobs). Loading a rejection
  file by RE-RUN REJECTED CARDS or LOAD DATA FILE strips the metadata
  column, keeps the original serials attached to the rows, and remains
  runnable as a data file; invalid or non-positive serials are refused.
- **Selected-row feeder pattern identification:** manual card selection
  now works over data rows excluding the header row, maps card #N to the
  N-th selected row, reports the original data-row serial in the SELECT
  ROWS dialog (`S.No`), PREVIEW, LIVE OUTPUT `#`, card-injection logs and
  rejection files, and updates the active job total to the selected row
  count.

### Changed

- Manual selection changes now emit a card-total update that keeps
  `PlcTraceability` (last-card auto-empty) and LIVE OUTPUT `Cards: done /
  total` in sync with the selected pattern. Loading a rejection file
  preserves original serials through manual selection and restores them
  when RE-RUN REJECTED CARDS is unticked.
- Rejection-file loading no longer exposes original rows as header data:
  the metadata column is stripped before format column validation and
  header detection.

## [0.9.073] - 2026-12-30

### Added

- **Verbose, state-synchronised main debug log:** the bottom LOGS panel now
  emits structured lines `[HH:MM:SS.mmm] LEVEL [CATEGORY] Message` with
  levels `STATE`/`INFO`/`OK`/`WARN`/`ERROR` and plain-English categories
  (`SYSTEM`, `STATE`, `MODE`, `DEVICE`, `PLC`, `JOB`, `BELT`, `PROD`,
  `TEST`, `UI`, `AUTH`, `FILES`). It records startup state, machine-state
  `OLD -> NEW` with mode/initialized/running/pause context, mode changes
  with active devices, speed target and measured-speed start/stop, PLC
  handshake transitions, deduplicated device status transitions, PLC
  alarms, card injection/completion, belt steps with station occupancy,
  production engine lifecycle and cycle timings, live output rows,
  save/auto-save/clear events, tab switches, admin login/password events
  and device-testing exchanges. Entries are kept up to 2000 with a header
  summary + latest preview, a **State** snapshot button, and a live
  **View** dialog with a current-state banner, level/category/search
  filters, Log State Snapshot, Copy, Save and Clear.
- **Pure log helpers** (`app/debug_log.py`) for entry formatting, category
  inference, filtering, production-line formatting and the one-line state
  snapshot.

### Changed

- **PRODUCTION LOGS now keeps only required production records:** PLC
  handshake transitions and alarm raised/cleared edges, one concise line
  per produced card (`Card #N · CHIP/UID/PNUMBER … -> GOOD/BAD`), and the
  live output table. Device-testing exchanges and periodic test reads are
  no longer mirrored there (they go to the main debug log and the DEVICES
  TESTING page). Production device logs are bounded to 2000 lines.
- Production engine poll errors are de-duplicated (a failing 5 ms poll no
  longer emits dozens of identical messages per second) and recovery is
  logged when reads succeed again.

### Fixed

- Removed raw PLC addresses (`R415`) from the EMPTY MACHINE operator log
  messages; logs now say `EMPTY MACHINE` only.
- Removed the duplicate/incorrect `cycle_done` main-log line that printed
  `"Production atr: good/bad"` alongside the detailed cycle event.
- Restored `CardProcessSystem.spec` to always build `dist\CardProcessSystem.exe`
  so `build.bat` copies the fresh build to `dist\CardProcessSystem_v<APP_VERSION>.exe`
  instead of leaving a stale hard-coded `v0.9.069` intermediate name.

## [0.9.072] - 2026-12-30

### Added

- **Proper rejection file:** cards that a device reports BAD for, and cards
  that entered production but produced no live output row (NOT PROCESSED),
  are collected during the run. Save Reject, Save All and auto-save on
  close write `<job>_reject.in` containing the **original data-file rows**
  for those cards (with the job header when the original file had one), in
  card-number order. Save Reject with nothing rejected says so and writes
  no file. (The old reject file scraped log lines, so it could not be run.)

### Fixed

- **RE-RUN REJECTED CARDS now runs the file:** ticking it and choosing a
  rejection file loads that file as the data file — numbering restarts at
  card #1 over its rows — using the same path as LOAD DATA FILE. Empty or
  header-only rejection files are refused. Unticking restores the
  previously loaded data file. Before, the chosen file was stored and
  never used.

## [0.9.071] - 2026-12-30

### Fixed

- **SEND TO TEST DATA (EZCAD) is reliable:** the button now makes sure
  EZCAD is open (launching `EzCad2.exe` from the TECHWARE folder with the
  selected `.ezd`, started in its own folder so its DLLs/config load),
  brings the EZCAD window to the front, presses F1, waits 1 s, presses F2,
  waits 2 s, and only then sends the test value to the laser. The window is
  found by process name (EZCAD's title is the open file, and at startup it
  shows a "Select User" dialog, so title matching alone missed it). Keys
  are sent with `SendInput` and focus is verified before F1 is pressed;
  nothing is sent when EZCAD cannot be opened or focused. Both laser
  buttons are disabled during the sequence, so it cannot be double-fired,
  and they are always re-enabled with the result. When the laser
  connection is not up, the value is typed into the EZCAD window (Unicode)
  instead of being lost.

## [0.9.070] - 2026-12-29

### Fixed

- **Pause/resume could mark a card twice:** PAUSE sent the engine through the
  "not running" path, which cleared its edge memory. A ready bit still ON
  after RESUME looked like a new card, so the laser (or ATR, NFC) ran again on
  the same card. Edge memory now survives PAUSE and clears only on a new run
  from IDLE or READY.
- **Device could run twice for one card:** a card that already had a result for
  a device, or a cycle still in progress for it, is now skipped.
- **Stale results after a numbering reset:** results from the previous
  numbering stayed attached to reused card numbers after a data-file load or a
  manual LAST CARD COMPLETED. They are now cleared.
- **Belt counter reset emptied the belt tracking:** a jump of more than 11
  stations in one poll (counter reset or bad read) shifted every card off the
  belt. It is now a warning, and the cards keep their stations.
- **Re-run cards missing from LIVE OUTPUT:** after a manual LAST CARD
  COMPLETED of N, rows above N stayed in the table and blocked the new rows.
  Those rows are now removed and the duplicate guard is reset above N.
- **Manual selection leaking into LIVE OUTPUT:** the selected row numbers were
  sent even with manual selection OFF, which changed the `#` column in a normal
  run. They are sent only while manual selection is ON.
- **`#` column with a manual selection:** it followed the table position, so a
  skipped card shifted every following number. It now follows the card number.
- **Device-test ATR script could overlap a production run:** the device test
  now holds the same contact-card lock as production.
- **Empty data file accepted:** loading a data file with no rows is refused.
- **CARDNO column choice:** the first CARDNO column in the header is used
  (a later match used to override it).

### Added

- Regression tests (`tests/`): traceability shifting and reset, engine
  pause/resume, duplicate guard, laser and ATR behaviour, LIVE OUTPUT `#`
  mapping. Run with `python -m unittest discover -s tests`.

## [0.9.069] - 2026-12-29

### Added

- **LIVE OUTPUT DATA in LASER MODE ONLY:** each card marked by the laser
  adds a row built from the loaded data file: `SINo` = belt sequence number,
  `CardSINo` = the row's `PNUMBER`, `ChipNo` = the row's `CARDNO`. One row per
  card number; loading a new data file clears the rows.

## [0.9.068] - 2026-12-29

### Changed

- **ATR chip number is ASCII text:** `ChipNo` from the APDU script's GET DATA
  response is always shown as ASCII text (`00`/`FF` padding removed,
  non-printable bytes dropped). The hex fallback is removed.
- **LIVE OUTPUT DATA in combined modes:** CONTACT + LASER MODE now records
  rows from the ATR chip number, and NFC + LASER MODE from the NFC UID, the
  same as their single-device modes.
- **Laser data confirmed:** the laser always receives the card's PNUMBER as
  plain text, in LASER MODE ONLY and in both combined modes. The card number
  and the chip number are never sent to the laser.

## [0.9.067] - 2026-12-29

### Added

- **CONTACT MODE ONLY live output:** the ATR station now fills LIVE OUTPUT
  DATA like NFC MODE ONLY. `SINo` = belt sequence number, `CardSINo` = the
  loaded data row's `CARDNO`, `ChipNo` = the chip number the card returns
  for the APDU script's first `Q` (GET DATA) step.
- **ATR runs the loaded APDU script:** production ATR was only checking
  that an ATR existed. It now runs the whole script on the card (serialised
  on the card), stops at the first failing step (failed `RST` tolerated),
  and reports GOOD only when the script passes. Without a script the station
  checks the ATR only and warns once.
- **Laser sends PNUMBER:** when the laser and the laser trigger are ready
  together, CPS sends the card's `PNUMBER` from the loaded data file to the
  laser. Nothing is sent, and the card is BAD, when the card has no data row.

### Fixed

- **Laser was always marked GOOD:** the engine sent the placeholder `TEST`
  and treated the `(ok, detail)` tuple from the laser as truthy. The result
  now follows the real send outcome, and the laser sends the job PNUMBER.
- **ATR production results not logged to the contact log:** the device name
  `atr` did not match the contact-log routing. It is now routed correctly.
- **Card number read late:** the card number and job data were read on the
  worker thread, after the belt could have moved. They are now read on the
  poll that sees the ready edge.
- **Laser cycle missed when trigger came after ready:** the laser now starts
  on the rising edge of ready AND trigger together.
- **NFC/chip value race:** the NFC UID was read from a shared attribute by
  the GUI thread. The chip number now travels with the result signal.

## [0.9.066] - 2026-12-29

### Fixed

- **Build output now always produces the current EXE:** the PyInstaller
  spec had a hard-coded `CardProcessSystem_v0.9.062` output name instead of
  the documented `dist\CardProcessSystem.exe`, so rebuilds were overwritten
  as an older-looking filename and smoke tests/launches could still hit
  stale versioned EXEs.  The spec now always builds `dist\CardProcessSystem.exe`
  and `build.bat` also writes a current versioned copy
  `dist\CardProcessSystem_v<APP_VERSION>.exe` (for v0.9.066:
  `CardProcessSystem_v0.9.066.exe`).  Wait-time linkage remains ATR
  `DM50.D`, NFC/ATS `DM52.D`, laser timeout `DM54.D`; changing the laser
  field writes `DM54.D` directly and polling reads the same register.

## [0.9.065] - 2026-12-29

### Changed

- **Device wait-time registers:** ATR wait time is now stored at `DM50.D`
  (was `DM50.U`), NFC/ATS wait time at `DM52.D`, and laser timeout at
  `DM54.D`.  The `.D` values are 32-bit integers, each occupying two DM
  words, so the two-word spacing avoids overlap.
- **Wait times must exceed the NFC BAD-result blocking window:** all
  three device wait times must be strictly greater than the 3-second NFC
  blocking time, otherwise the PLC could time out before the delayed BAD
  result bit is asserted.  The minimum is now `3001 ms`, the default
  remains `5000 ms`, and the maximum remains `10000 ms`.  A wait value
  read from the PLC below the minimum is raised to the safe minimum in
  the UI and written back once (values are polled live and writes still
  run on a worker thread).  The production engine derives its 3 s scan
  window from the same shared blocking constant.

## [0.9.064] - 2026-12-29

### Changed

- **NFC BAD result waits for the 3-second scan window:** a BAD NFC result
  bit (`R1510`) is not asserted until the full 3 s scan timeout has
  elapsed, whether the reader call blocked until timeout or returned an
  error early.  A successful UID scan still reports GOOD immediately.
  The inventory command now accepts a per-call timeout bounded to the
  remaining scan window, and result-bit pulses are serialised so
  concurrent worker threads cannot overlap good/bad writes.

## [0.9.063] - 2026-12-29

### Added

- **LIVE OUTPUT DATA in NFC MODE ONLY:** after an NFC scan completes at
  station 07, the card's belt sequence number selects the matching data
  file row and adds a live output row: `SINo` = belt sequence number,
  `CardSINo` = the row's `CARDNO`, `ChipNo` = scanned NFC UID.  Job files
  with a `PNUMBER CARDNO` header (or no header) are supported and the
  `CARDNO` column is resolved from the format/data header.  Loading a
  new data file clears the live output rows and sets `Cards: done / total`
  to the number of card data rows.  Duplicate output rows for the same
  card number are ignored.

## [0.9.062] - 2026-12-29

### Fixed

- **Card numbers injected at DOUBLE CARD on a GOOD card:** card numbering
  is now driven by the DOUBLE CARD station good bit (`R1001`) instead of
  the feeder pulse (`R1000`), which could be missed between polls and
  leave stations showing a card with `—`.  When a card at DOUBLE CARD is
  GOOD, the next sequence number is injected at station 02 and shifts
  one station at a time with the belt.  Cards that are not good at DOUBLE
  CARD do not disturb the process numbering sequence.  Injection is
  evaluated after the belt shift settles so the bit belongs to the card
  at DOUBLE CARD.

## [0.9.061] - 2026-12-29

### Changed

- **LAST CARD COMPLETED stores only the last processed card number:**
  good/bad status no longer changes or qualifies the field.  When any
  card completes at the outfeeder its number is recorded as
  `Last card completed: #N` regardless of good or bad, and the log shows
  `Last card processed: #N`.

## [0.9.060] - 2026-12-29

### Fixed

- **No card left without a number in PLC CONTROL:** a physical card could
  reach a station with `—` shown when the feeder sensor did not pulse low
  between consecutive cards or when a new feeder edge arrived while
  position 1 was still occupied.  Card entry is now detected from the
  feeder rising edge **or** an occupied feeder after position 1 becomes
  empty, and new-card events are queued until position 1 is free instead
  of overwriting an existing card number.  Every card on stations 01-10
  now always carries its number.

## [0.9.059] - 2026-12-29

### Fixed

- **Feeder numbering starts from the given last card:** manually setting
  LAST CARD COMPLETED to `#N` now resets card traceability so the first
  card fed becomes `#(N + 1)` and each subsequent card increments by one
  (`N+2`, `N+3`, …).  Loading a data file still resets the sequence to #1.
- **Card numbers shift one station at a time:** belt movement is processed
  before a simultaneous feeder edge, existing cards shift first and the
  new card is numbered at the feeder afterwards.  Belt steps now accumulate
  from DM10.DF (80 mm each) instead of being lost when a single poll reads
  less than one step.
- **PLC-managed rejection:** CPS no longer moves BAD cards to the rejection
  buffer; it only maintains the sequential card numbers on main belt
  stations 01-10, while the PLC decides which card goes to rejection.
- **Numbering works in any mode:** traceability polls continuously while
  the PLC is connected rather than only in RUNNING state, independent of
  the selected production mode.

### Added

- **Current card number on PLC CONTROL:** every main-belt station box now
  shows the current card number below the station number (`#123`, or `—`
  when empty).  Rejection-buffer stations 11-12 are PLC-managed and show
  `—`.

## [0.9.058] - 2026-12-29

### Fixed

- **Card numbering off-by-one:** loading a data file now sets the card
  counter to `number - 1`, so the first physical card entering the feeder
  is card **#1** (previously the first card became #2 and row 1 of the
  data file was skipped).
- **Card results preserved after completion:** station-10 completion now
  reads device results with `.get()` instead of `.pop()`, so per-card
  results remain queryable after the card leaves the belt (needed for
  output file generation).
- **PLC disconnect keeps card counter:** reconnecting no longer resets
  the card numbering to 0; only belt positions are cleared because they
  are unknown after a disconnect.
- **Duplicate R415 removed:** automatic EMPTY (R415) now fires only once
  when the last card reaches the feeder; the redundant station-10
  completion trigger was removed. The PLC turns R415 off automatically.
- **Production results without a card:** subsystem results and
  `card_traced` signals are skipped when no card is at the station,
  avoiding `None`/`0` card numbers in results and logs.
- **Last-card check exact match:** `is_last_card()` now uses `==`
  instead of `>=`.

## [0.9.057] - 2026-12-29

### Added

- **Automatic EMPTY (R415) when last card reaches feeder:** when the last
  card number from the loaded data file arrives at the feeder (position 1,
  R1000 rising edge), CPS immediately turns on R415 to empty the machine.
  This frees the feeder for the next batch to load again.  The EMPTY
  button on the toolbar also triggers R415 manually at any time.

## [0.9.056] - 2026-12-29

### Changed

- **Removed duplicate "FORCE RESET CARD #" button:** The "LAST CARD COMPLETED"
  button now serves both purposes (set last completed card + force-reset with
  confirmation dialog).  Only one button remains for setting the last card
  number.

## [0.9.055] - 2026-12-29

### Added

- **Big data file sequential processing:** when a data file is loaded,
  the card counter resets to 1 and the total card count is stored from
  the file line count.  Each card processed at station 10 updates the
  "LAST CARD COMPLETED" field in CONTROLS.
- **Automatic machine empty at end of job:** when the last card in the
  data file completes at station 10, CPS turns on **R415** to empty the
  machine (eject any remaining cards from the belt).
- **EMPTY button:** new **EMPTY** button on the toolbar (top left, next
  to INITIALIZE) manually turns on **R415** to empty the machine at any
  time.  Enabled in READY / RUNNING / PAUSED / FINISHED states.

## [0.9.054] - 2026-12-29

### Added

- **Card traceability thread-safety:** ``CardTraceability`` now guards all
  shared state (card numbers, results, processed set) with a
  ``threading.Lock`` so the 5 ms poll thread and production worker threads
  never read/write the dictionaries at the same time.
- **Card number starts from first on file load:** loading a data file
  resets the card counter to 1 and clears the last-completed display.
- **Last card number auto-updates:** when a card completes at station 10
  (outfeeder), the Controls window's "LAST CARD COMPLETED" field updates
  automatically with the card number and GOOD/BAD status.
- **Force-reset last card number:** new "FORCE RESET CARD #" button in the
  CONTROLS window lets the operator set the last completed card number to
  any value with a confirmation dialog.
- **Station 10 rejection handling:** GOOD cards at station 10 disappear
  (completed). BAD cards shift to position 11 (rejection buffer).

## [0.9.053] - 2026-12-29

### Changed

- **Production engine no longer reads busy bits:** ``R1200-R1208`` are no
  longer polled or used by the production engine and are available for
  other purposes.  Ready bits (R1500-R1503) alone trigger each subsystem.
  The inter-device busy interlock is removed; each device fires on its own
  ready-bit rising edge.

## [0.9.052] - 2026-12-29

### Changed

- **Card traceability corrected per PLC bit map:** feeder card-present
  sensor is ``R1000`` (not R30000/IN1); removed DM41.U card-number
  registers entirely; belt position now read from ``DM10.DF`` double
  float (80 mm per step).  Card numbers shift forward one station per
  belt step; cards are never rejected — only per-device good/bad results
  are recorded against each card number.

## [0.9.051] - 2026-12-29

### Added

- **Card traceability on the transport belt** (`app/plc_trace.py`): card numbers
  enter at the feeder (1, 2, 3 ...) and shift forward one station on every belt
  step.  Every card keeps its number through all stations — cards are never
  rejected or skipped; only their per-device good/bad results are recorded.
- **Card number devices:** feeder card-present sensor (R30000 / IN1), card
  counter (DM40.U), card-number position registers (DM41.U ...), belt position
  (DM10.L).  Written to the PLC so station code can read each card number.
- **Production results traced by card number:** each (device, card_number)
  good/bad result is recorded once; a card can be GOOD at ATR and BAD at Laser.
- Wiring: `CardTraceability` + `ProductionEngine` connected in `MainWindow`;
  results logged per card number.

## [0.9.050] - 2026-12-29

### Fixed

- **Production result bit addresses corrected:** production.py was writing
  good/bad result bits to invented addresses (R1600-R1605). Now uses the
  existing ``app/plc_results.py`` definitions: ATR GOOD R1507 / BAD R1508,
  NFC GOOD R1509 / BAD R1510, Laser GOOD R1511 / BAD R1512.

## [0.9.049] - 2026-12-28

### Added

- **Production engine** (`app/production.py`): polls PLC device ready bits
  every 5 ms while the machine is in RUNNING mode and runs the active
  subsystem(s) for the current operating mode.
- **Subsystems:** ATR (contact APDU script), NFC (card scan), Laser (column
  data send). Each sets its mutually-exclusive good/bad result bit on
  completion; failure sets *_bad only.
- **Inter-device dependency:** when two devices are active in one mode
  (CONTACT + LASER, NFC + LASER), each checks the other's busy bit before
  starting so they are never busy at once.
- **Rising-edge detection:** each subsystem fires once per ready bit
  OFF->ON transition.

## [0.9.048] - 2026-12-28

### Added

- **Transport mode device activation:** `app/plc_transport.py` defines which
  devices (ATR/contact, NFC, laser) are active in each working mode:
  TRANSPORT ONLY (none off), CONTACT ONLY (ATR), NFC ONLY (NFC), LASER ONLY
  (laser), CONTACT + LASER (ATR + laser), NFC + LASER (NFC + laser). Devices
  are independent for starting work but dependent on each other's busy bit
  when two are active in one mode.
- **Device PLC bit map:** ready (R1500-R1502), busy (R1203/R1205/R1206),
  good (R1600/R1602/R1604) and bad (R1601/R1603/R1605) result bits for ATR,
  NFC and laser.
- **Device wait times:** editable ATR/NFC/laser wait times (1 ms unit, max
  10 s) in the PLC CONTROL window, stored at DM50.U/DM51.U/DM52.U and polled
  live from the PLC.

## [0.9.047] - 2026-12-28

### Changed

- **START/PAUSE reworked per new PLC handshake:**
  - START pulses ``B03`` ON for 500 ms; clickable when initialized and not
    running normally (R400 ON with B01 OFF). When paused (R400 ON with
    B01 ON), START resumes the machine.
  - PAUSE pulses ``B04`` ON for 500 ms; clickable only while running
    (R400 ON). Yellow when B01 is ON (paused), light blue when B01 is
    OFF. When B01 is ON, PAUSE is enabled but sends nothing.
  - B01 (pause flag) is now polled every 400 ms alongside R400.

## [0.9.046] - 2026-12-28

### Changed

- **PLC ERROR window auto-pops** when a new PLC error becomes active (no manual click needed).
- **PLC ERROR window shows two sections** with timestamps: ACTIVE (red, bit ON) and RESOLVED (green, bit OFF), listed separately.
- **Sliding arrow button color:** green when no active errors, red when any error is active.
- Error window opens positioned next to the sliding arrow button and follows it when dragged.

## [0.9.045] - 2026-12-28

### Changed

- **PLC ERROR window shows only PLC error bits** (R2000-R2015, R2100-R2115):
  contact reader, NFC reader and other device errors no longer appear in
  the PLC ERROR popup — they stay in the general LOGS page only.
- **Error color coding:** active errors (bit ON) are shown in **RED**;
  resolved errors (bit OFF) are shown in **GREEN**. Each error lists its
  timestamp and stays visible until the PLC bit clears.
- **Live updates:** opening the PLC ERROR window while errors are active
  shows them immediately; error state changes (active → resolved) update
  the dialog in real time while it stays open.

## [0.9.044] - 2026-12-28

### Changed

- **Initialize button now handles the mid-initialization state (R301):**
  the software polls both R300 (initialized) and R301 (initializing)
  every 400 ms. R301 ON while R300 OFF → amber "INITIALIZING…" button,
  disabled until R300 comes ON (green "INITIALIZED") or R301 drops back
  to red "INITIALIZE" (clickable). Clicking while R301 is ON sends
  nothing (double-init guard).

## [0.9.043] - 2026-12-28

### Changed

- **Initialize button now driven by PLC bit R300:** the software polls R300
  every 400 ms while connected. R300 ON → green "INITIALIZED" button,
  **disabled** (not clickable). R300 OFF → red "INITIALIZE" button,
  clickable. Clicking it pulses ``B02`` ON for 500 ms, then OFF, on a
  worker thread (GUI never blocks). Initialized state is confirmed only by
  the R300 poll — never optimistically on the click or write.

## [0.9.042] - 2026-12-27

### Fixed

- **NFC auto-inventory Apply now respects both checkboxes:** when either
  protocol is changed, the current reader flags are read and both protocols
  are synchronized, so unchecking one no longer leaves it enabled.
- **Parameter dialogs handle incomplete or malformed settings safely:**
  unavailable NFC values do not mark checkboxes, ATR protocol changes are
  applied only when explicitly selected, and Apply writes only settings with
  a known baseline when reader reads fail.

### Changed

- ATR parameters use a scrollable, centered dialog; testing exchange logs
  distinguish successful and failed responses by color.

## [0.9.041] - 2026-12-27

### Changed

- **NFC network settings are now read-only:** IP, subnet mask,
  gateway, primary/secondary DNS, server IP, MAC and client/server
  ports display the reader's actual values but cannot be edited (the
  editable spin-box ports became plain read-only text fields), and the
  **NetBIOS Name row is removed**. The confirmation prompt, reconnect
  flow and network-write/rollback path in the parameter apply logic
  are gone — Apply now only ever writes RF power, auto-inventory and
  relays.

## [0.9.040] - 2026-12-27

### Changed

- **NFC Parameters editor expanded:** Save/Load buttons removed (no
  file storage needed); the dialog opens centred on the main window
  with scrollable content. Added editable **relays** (Relay 1/2 +
  auto-off timer) and editable **network settings** (IP, subnet,
  gateway, DNS, server IP, MAC, ports, NetBIOS) — network changes ask
  for confirmation, write only changed fields (device IP last, with
  rollback), then reconnect at the new address. Auto-inventory status
  now decodes into its checkboxes (see v0.9.039).

### Fixed

- Snapshot port values are normalized to int so unchanged ports are no
  longer mistaken for network changes on every Apply.

## [0.9.039] - 2026-12-27

### Fixed

- **NFC TCP fields unavailable (35-byte TCPConfig):** this firmware
  returns its TCP configuration without the 16-byte NetBIOS name field
  (35 bytes), which the vendored parser rejected (≥50 bytes required).
  `TCPConfig.from_bytes` now accepts the 34-byte core layout (name
  optional), so IP/subnet/gateway/MAC/ports populate from the reader.
- **Auto-inventory checkboxes lied:** the status reply's first byte is
  a flags bitmask (`0x03` = both ISO 15693 and 14443A auto-inventory
  ON in the screenshot, while the UI showed both off — an Apply would
  have wrongly disabled both). The popup now decodes it into the
  checkboxes and shows it human-readably, with the raw hex in the
  tooltip. Short reader-info replies are shown as hex instead of a
  bare generic string.

## [0.9.038] - 2026-12-27

### Added

- **PARAMETER button for the NFC READER card** (bottom-right, mirroring
  the contact reader): opens an NFC Parameters editor powered by the
  RRHFOEM04 library over the *existing* connection
  (`app/nfc_parameters.py`). Read-only reader info/IP/subnet/gateway/
  MAC/ports on top; editable **RF Power** (100/200 mW) and
  **auto-inventory** toggles (ISO 15693 / 14443A) below, with
  Read / Apply (then read-back) / Beep Test / Save to File… /
  Load from File… / Close. Network identity fields stay read-only
  here so an edit cannot strand the reader at a new address.

## [0.9.037] - 2026-12-27

### Fixed

- **NFC section buttons in DEVICES TESTING:** NFC INFO and NFC BEEP in
  the NFC READER column were wired to the scan handler; they now call
  `reader_info()` and `beep()` respectively (SCAN still inventories).
  Every NFC action appends a timestamped `[HH:MM:SS] COMMAND ->
  RESPONSE (STATUS)` line to the NFC section's EXCHANGE LOG in order,
  and CLEAR empties that section log. Also removed the dead main-table
  code in `_append_row` (the redesigned layout has no such table —
  referencing it crashed the slot) and made RESET LOG clear both
  section logs safely.

## [0.9.036] - 2026-12-27

### Fixed

- **NFC auto-connect robustness:** the reader connect timeout is now
  6 s (embedded TCP stacks can be slow to accept), while command
  timeouts stay at 3 s. Verified against a fake reader that appears
  *after* the software has started: the supervisor's retry attaches
  automatically with no operator action.
  (Diagnosis note: a reader that answers ping/ARP but accepts no TCP
  connection on 9090 from any interface is not listening — power-cycle
  it, ensure TCP *server* mode on port 9090, and that no other host
  holds its single TCP session; the software then connects on its own.)

## [0.9.035] - 2026-12-27

### Fixed

- **NFC reader not connecting automatically:** some RRHFOEM04 firmware
  revisions answer CRCs LSB-first (protocol PDF) while the library
  defaults to MSB-first (SDKs), so every info response failed CRC
  validation and the auto-retry loop never reached CONNECTED. Connect
  now probes both CRC byte orders, remembers the working one for all
  later connections, and only fails after both are refused. Auto-connect
  at launch and reconnect after a lost link are covered by tests
  against a fake reader (including a little-endian-CRC server).

## [0.9.034] - 2026-12-27

### Changed

- **NFC reader now uses the vendored RRHFOEM04 library**
  (`app/rrhfoem04.py`, Protocol v2.2): `app/devices/nfc.py` keeps its
  `Device` interface (connect/status/logs, inventory/beep/reader-info,
  legacy `send_command`/`buzzer` compat) but all framing, CRC checks,
  command-echo validation, deadlines and reconnects come from the
  library. The hand-rolled receiver is gone. Disconnect closes the
  client on a worker thread so it cannot freeze the window behind an
  in-flight command.

## [0.9.032] - 2026-12-27

### Changed

- **ATR popup layout:** the T0/T1 selector moved from the ATR section
  into **READER PARAMETERS**; the ATR section now shows
  **CARD SUPPORTED PROTOCOL** (read-only, parsed from the card ATR's
  TD interface bytes — e.g. the screenshot card offers T0) next to
  ATR READER INFO. Selecting T0/T1 in Reader Parameters + Apply still
  renegotiates the connection at that protocol.

## [0.9.031] - 2026-12-27

### Added

- **ATR READER CURRENT PROTOCOL is selectable (T0/T1):** the readout is
  now a T0/T1 combo. Pressing Apply renegotiates the existing card
  connection at the requested protocol (`ContactReader.
  reconnect_protocol`, with connection rebuild at the previous
  negotiation if the card refuses it), verifies by read-back, and only
  reports success when the negotiated protocol matches.

### Fixed

- **ATR fields unavailable while the reader was connected:** reads and
  applies now run over the already-open contact connection (escapes via
  `connection.control`, ATR via `getATR`, protocol via `getProtocol`)
  instead of opening a second `SCardConnect` that collides with it;
  the library's own connection is only a fallback when none is open.

## [0.9.030] - 2026-12-27

### Fixed

- **ATR READER INFO / ATR READER CURRENT PROTOCOL "Unavailable
  (SCardConnect…)" while the contact reader was connected:** the
  extended library's own direct `SCardConnect` fails when the app's
  main contact connection already holds the reader (the reader does
  support T0 and T1 — the negotiated protocol is simply read from the
  existing connection). Reads *and* applies now go over that existing
  connection when present (`_ExistingConnectionReader` in
  `app/atr_parameters.py`: escapes via `connection.control`, ATR via
  `getATR`, protocol via `getProtocol`) and fall back to the library's
  own connection only when the main one is absent. Connect failures
  also fill ATR/protocol from the supplied card data instead of
  blanking them, with short clean messages.

## [0.9.029] - 2026-12-27

### Fixed

- **ATR READER INFO / ATR READER CURRENT PROTOCOL fields:** these now
  come from the already-open contact connection when available instead
  of a second `SCardConnect`/`SCardReconnect` (which failed while the
  app's own connection held the reader — the red-box
  "Unavailable (SCardConnect…)" reports). Busy/no-card failures show
  short clean text with the full message in the tooltip, and the long
  protocol label no longer clips.
- **Voltage classes clarified:** all three classes (5V/3V/1.8V) can be
  enabled together — the reader tries each in its power-up sequence
  until the card answers. The popup now says so under the checkboxes.

## [0.9.028] - 2026-12-27

### Changed

- **ATR popup renamed fields + reliable parameter changes:** "ATR Info"
  is now **ATR READER INFO** and "ATR Current Protocol" is now
  **ATR READER CURRENT PROTOCOL** (shown as T0/T1). Applying writes
  only fields changed vs the last actual read, stops at the first
  failed write, rolls back already-changed fields to the snapshot,
  and always reads back the verified actual values.

### Added

- **Kept current + factory-default settings:** the software always
  persists the current ATR settings (`atr_parameters_store.json`) and
  the factory defaults (ISO, all voltage classes, 4.8 MHz ÷10, ETU 372);
  the popup opens pre-filled with the kept current set, successful
  reads/saves update it, and **Restore Defaults** loads the defaults
  into the controls (written to the reader only on Apply).

## [0.9.027] - 2026-12-27

### Changed

- **ATR Parameters popup is now a proper editor:** read-only ATR Info /
  ATR Current Protocol on top; editable Reader Mode, voltage-class
  checkboxes, clock-frequency combo and ETU spin (with live baud
  preview) below; **Read from Reader / Apply to Reader / Save to
  File… / Load from File… / Close** buttons. Save/Load use a JSON
  parameter file; loading only fills the controls — nothing reaches
  the reader until Apply, which then reads back actual values.
  No-card ATR/protocol now show clean text instead of the raw
  SCardReconnect error, and long values use selectable fields that
  cannot clip.

### Fixed

- PC/SC reader enumeration is serialized through one lock so the
  refresh, auto-connect and ATR workers cannot call the native
  `SCardListReaders` concurrently.

## [0.9.026] - 2026-12-27

### Added

- **PARAMETER button** in the CONTACT READER card (bottom-right):
  opens an ATR Parameters popup powered by the vendored extended ATR
  library (`app/atr_parameters.py`, read on a worker thread) showing
  ATR Info, ATR Current Protocol, ATR Current Voltage Level, ATR
  Current Frequency and ATR Baud Speed (clock ÷ ETU). Per-field
  failures (no card, escape commands disabled, non-SCR3310 reader)
  degrade to "Unavailable (…)" instead of failing the popup.

## [0.9.025] - 2026-12-27

### Added

- **LOGS window** (`app/ui/logs_page.py`), copied from the Card Perso
  LOGS red-box panel: PLC EXCHANGE LOG (TIME/INPUT → RESULT, green/red,
  confirm-gated Clear) over LASER EXCHANGE LOG on the left, LIVE OUTPUT
  DATA (#/SINo/CardSINo/ChipNo) with `Cards: done / total` counter on
  the right, in a 1:2 splitter. Fed by PLC error edges, initialize/run
  transitions and device-testing exchanges; production cards will use
  `add_output_row`. New LOGS tab (index 6); PRODUCTION stays a placeholder.

## [0.9.024] - 2026-12-27

### Added

- **CONTROLS window** (`app/ui/controls.py`), replacing the placeholder:
  the Card Perso CONTROL red-box settings panel copied with the same
  buttons/features — LOAD FORMAT FILE / LOAD DATA FILE with previews,
  RE-RUN REJECTED CARDS (tick arms Choose), LOAD APDU SCRIPT (validated,
  preview), OUTPUT FOLDER, LASER COLUMNS (demand vs available), CHIPNO
  DIGITS (start/length window), SELECT EZD + test data, MANUAL CARD
  SELECTION (confirm-gated toggle, SELECT ROWS dialog, PREVIEW, count)
  and LAST CARD COMPLETED (confirm-gated setter). Settings are held as
  page properties for the future production engine; no engine is wired
  yet. PRODUCTION remains a placeholder.

## [0.9.023] - 2026-12-27

### Changed

- **IDLE means zero speed:** entering the IDLE machine state clears the
  speed window, reads 0 cards/hour and stops `R1000` polling even if
  `R400` still signals running; measuring resumes (clean baseline) only
  after leaving IDLE.

## [0.9.022] - 2026-12-27

### Changed

- **Speed is measured while running, in cards/hour; MEASURE button
  removed.** The v0.9.021 measure button and its 10-second triggered
  window (pulses/minute) are gone. Now `R1000` rising edges are counted
  automatically only while the machine is running (`R400` ON), as a
  trailing 10-second average displayed in SPEED as cards/hour
  (edges × 3600 / 10 s, clamped to the 0-9999 display). Not running
  reads 0 and polls nothing.

## [0.9.021] - 2026-12-27

### Added

- **SPEED MEASURE button** (`app/speed_measure.py`): measures average
  machine speed from rising edges of `R1000` over a 10-second window
  (polls every 20 ms on a worker thread; the button counts down and is
  disabled while measuring) and sets the SPEED value to
  edges × 60 / window. `R1000` is polled only during measurement;
  read failure/disconnect aborts without changing SPEED, and the first
  sample is a baseline (no false edge).

## [0.9.020] - 2026-12-27

### Added

- **PAUSE FLAG bit noted** (`B01`, `PAUSE_FLAG_DEVICE` in
  `app/run_control.py`): defined for future pause-flag work, silent for
  now — not read, written, polled or shown anywhere.

## [0.9.019] - 2026-12-27

### Added

- **PLC run handshake** (`app/run_control.py`): START is clickable only
  while the machine is initialized (`R300` ON) and not running; clicking
  sends `B03` ON once on a worker thread. `R400` is polled every 400 ms
  and alone drives RUNNING/PAUSED machine state — a successful write
  never marks running optimistically. PAUSE uses the same `B03` bit
  (sets it OFF) and is clickable only while running. Guards: no send
  while uninitialized (START), not running (PAUSE), a send in flight,
  or disconnected; read failures fail safe to not-running, de-duplicated.

## [0.9.018] - 2026-12-27

### Added

- **PLC initialize handshake** (`app/initialize.py`): clicking
  INITIALIZE sends `B02` to the PLC once (worker thread; nothing sent
  while already initialized, while a send is in flight, or while the
  PLC is disconnected). `R300` is polled every 400 ms while connected:
  ON shows the toolbar button as green **INITIALIZED** and blocks
  re-sends; OFF — including emergency/power-cut release of `R300` —
  shows red **INITIALIZE** again. Green comes only from the `R300` poll,
  never from the click or a successful write. Read/write failures log
  (de-duplicated) and fail safe to not-initialized.

## [0.9.017] - 2026-12-27

### Added

- **PLC result bits noted for future work** (`app/plc_results.py`): ATR
  RESULT GOOD `R1507` / BAD `R1508`, ATS RESULT GOOD `R1509` / BAD
  `R1510`, LASER RESULT GOOD `R1511` / BAD `R1512` — recorded as
  `RESULT_BITS` constants only. These are the bits CPS will set on the
  PLC when it completes a result; for now they are not read or written
  anywhere, and are bundled into the EXE for that future work.

## [0.9.016] - 2026-12-27

### Added

- **PLC ready bits noted for future use** (`app/plc_ready.py`): ATR READY
  `R1500`, ATS READ `R1501`, LASER READY `R1502`, LASER TRIGGER READY
  `R1503` — recorded as `READY_BITS` constants only. Silent for now:
  not polled, not logged, not shown in the UI, bundled into the EXE for
  future work.

## [0.9.015] - 2026-12-27

### Added

- **PLC busy bits noted for future use** (`app/plc_busy.py`): FEEDER BUSY
  `R1200`, DOUBLE BUSY `R1201`, COLOR BUSY `R1202`, ATR BUSY `R1203`,
  FLIP BUSY `R1204`, ATS BUSY `R1205`, LASER BUSY `R1206`, OUTFEEDER BUSY
  `R1207`, CENTERING BUSY `R1208` — recorded as `BUSY_BITS` constants
  only. They are silent for now: not polled, not logged, not shown in
  the UI, and bundled into the EXE for future ATR/busy work.

## [0.9.014] - 2026-12-27

### Added

- **PLC error polling every 20 ms** (`app/plc_errors.py`): the 32 error
  bits `R2000`-`R2015` and `R2100`-`R2115` (FEEDER DOWN/UP, DOUBLE CARD,
  COLOR SENSOR, ATR, FLIP, LASER, OUTFEEDER, SERVO, spares, wait errors —
  full table in `ERROR_BITS`) are read on a worker thread whenever the
  PLC is connected. Rising edges log ERROR and appear in the error popup
  exactly once per activation; clears log OK; disconnect/reconnect and
  read failures never duplicate or flood. Slow reads skip ticks instead
  of piling up.

### Fixed

- **Main-window wiring after the error popup:** the startup wiring block
  (device/page logging, mode tracking, auto-connector start) sat after
  `dlg.exec()` inside `_show_errors`, so it only ran after the popup was
  first closed (and re-ran on every opening). It now runs once in
  `_wire()` at startup, and the error poller connects there too.

## [0.9.013] - 2026-12-25

### Added

- **TRANSPORT ONLY MODE** in the Modes window, with the same behaviour
  as the other working modes: its lamp is `LR0`, the six lamps `LR0`-`LR5`
  are one-hot, written on a worker thread when the operator selects a
  mode and tracked online every 400 ms (adopted from the PLC on connect).
  It is the first of the six mode buttons; the default mode until the PLC
  is reached remains CONTACT + LASER MODE.

## [0.9.012] - 2026-12-25

### Changed

- **PLC CONTROL enable addresses:** COLOR SENSE toggle now reads/writes
  `LR100` and FLIPPER toggle now reads/writes `LR101` (previously
  `R1400` / `R1401` in v0.9.011). All other behaviour unchanged.

## [0.9.011] - 2026-12-25

### Added

- **PLC CONTROL enable toggles:** two buttons under the station strip —
  **COLOR SENSE** (`R1400`) and **FLIPPER** (`R1401`). Their ON/OFF state
  follows the live PLC bits (polled with the station banks every
  400 ms), clicking toggles the bit via the ordered worker-thread write
  queue, failed writes revert to the last PLC state and log, and the
  buttons lock while disconnected or enable bits are unread.

## [0.9.010] - 2026-12-25

### Fixed

- **UI overlap on smaller/scaled displays:** the PLC INPUT & OUTPUT,
  PLC MANUAL CONTROL and PLC CONTROL pages are now wrapped in scroll
  areas (`_scrollable` in `app/ui/main_window.py`). When the window or
  the display's logical area (e.g. a scaled 1366×768 screen) is smaller
  than a page's minimum size, the page keeps its minimum size and
  scrolls instead of being squeezed until widgets overlap or clip.
  At 1366×768 everything still fits with no scrollbars. (DEVICES &
  MODES and DEVICES TESTING already scroll internally.)
- PLC IO tiles use slightly tighter margins/spacing so that page also
  fits 1366×768 without a horizontal scrollbar.

## [0.9.009] - 2026-12-25

### Changed

- **SCR3310 V2 library moved:** the vendored library now lives in
  `app/extended_atr/` (import as `app.extended_atr`, e.g.
  `from app.extended_atr import SCR3310V2Reader`), and the EXE bundles
  it under that name. Library code itself is unchanged.

### Removed

- **SCR3310 tests folder deleted** (`tests/test_scr3310v2.py` and the
  `tests/` directory) at the operator's request.

## [0.9.008] - 2026-12-25

### Added

- **Vendored SCR3310 V2 library (`scr3310v2/`, v1.0.0)** for future ATR
  work: the Identiv SCR3310 V2 contact-reader library (built on pyscard,
  already a project dependency) added unchanged at the repo root, with
  its upstream README (`scr3310v2/README.md`, incl. the Windows
  `EscapeCommandEnable` registry prerequisite for CCID escape commands)
  and upstream unit tests (`tests/test_scr3310v2.py`, 18 tests). It is
  importable (`from scr3310v2 import SCR3310V2Reader`,
  `get_atr()`, `transmit_apdu()`, `get_info_extended()`) and bundled into
  the single-file EXE via PyInstaller hidden imports. Not yet wired into
  the live CONTACT READER path — that integration is future work.

## [0.9.007] - 2026-12-24

### Fixed

- **Automatic reconnect after a lost PLC/NFC link:** a detected lost link
  now reports ERROR (retryable) instead of WAITING, which the supervisor
  skipped forever — PLC and NFC now genuinely reconnect on their own
  after a lost link while the operator did not disconnect.
- **NFC TCP framing:** responses are reassembled across TCP chunks using
  the LENGTH byte with a persistent receive buffer (leftover bytes are
  kept for the next frame), instead of one raw `recv()` per command.
- **Socket leaks:** failed PLC/NFC connect attempts now close the
  half-open socket, and replacing a live PLC client / NFC or contact
  connection closes the old one.
- **Stale indications after disconnect/read failure:** poll results that
  race with a disconnect are discarded; a failed manual-page read locks
  the outputs until a good read returns, and disconnect clears the
  output/position indications to unknown.
- **Contact reader connect race:** DISCONNECT now cancels an in-flight
  connect (generation guard) so a slow reader open cannot resurrect a
  disconnected reader; reader enumeration runs off the GUI thread.
- **Laser print test:** sending runs on a worker thread (never blocks the
  GUI), targets only the most recently connected laser client, and a
  restart no longer logs spurious disconnects or leaves a stale accept
  loop. The listener also retries after a bind ERROR (log de-duplicated).
- **PLC DISCONNECT no longer freezes the window** while a read is in
  flight: the client close runs on a worker thread.
- **Dead links no longer masquerade as “no card”:** NFC/contact command
  failures record `io_error`; DEVICES TESTING reports them as ERROR rows.
- **Momentary PLC outputs cannot stick ON:** a failed jog/home/step write
  queues one safety OFF retry, and a jog held across a lost link is
  driven OFF on reconnect.

## [0.9.006] - 2026-12-24

### Changed

- **PLC CONTROL station colours are now light:** good stations use light
  green, bad stations (01-10) use light blue, and the two rejection-buffer
  stations use light red — red is reserved for rejection only and no other
  station ever turns red. Station 11 is solid light red; station 12 (last)
  flashes between light red and white. The legend swatches match.

### Fixed

- **Station numbers are now black and bold** (`13 px`, weight `900`) in
  every station box, whatever its state, instead of white/muted text on
  dark colours.

## [0.9.005] - 2026-12-24

### Added

- **Live PLC station monitoring (PLC CONTROL):** each station n reads its
  good bit from `R1000+(n-1)` and its bad bit from `R1100+(n-1)` (banks
  `R1000-R1011` and `R1100-R1111`). Both banks are polled every 400 ms on
  a worker thread while the page is visible and the PLC is connected.
  Disconnect and read failures reset all stations to idle; read failures
  are logged once per distinct error.

### Changed

- **Station colours:** good = green, bad = blue. The two rejection-buffer
  stations show red when their bad bit is ON: station 11 is solid red and
  station 12 (the last) flashes red (`450 ms`). If both bits are ON for a
  station, bad takes priority. The legend reflects all five styles
  (IDLE, GOOD CARD, BAD CARD, REJECTION, FINAL REJECT).

### Fixed

- The PLC CONTROL overview hint now wraps instead of forcing horizontal
  overflow at 1366-pixel width.

## [0.9.004] - 2026-12-24

### Changed

- **Transport panel alignment/consistency:** the transport section now has
  three equal-width columns. `ACTUAL POSITION`, `OFFSET` and `STEP SPEED`
  share the same caption style, baseline and placement above their
  controls; the position readout, offset/speed fields and SET button all
  share the same height and vertical alignment, and values are centred.
  The JOG/HOME/STEP row uses the same control height. Typography remains
  large and bold.

## [0.9.003] - 2026-12-24

### Changed

- **FLIP SIDE 1 / FLIP SIDE 2 interlock:** these output buttons are now
  enabled only when the PLC is connected, the machine is in MANUAL mode
  and the FLIP UP input is ON. They stay disabled while FLIP UP is OFF or
  unknown (AUTO mode, disconnected, or read failure), and the button
  handler rejects toggles that bypass the interlock. All other manual
  outputs and ALL OFF remain governed by the connected + MANUAL interlock.
- **Transport panel typography:** the transport section now uses larger,
  bolder text throughout (section title, values/captions, position
  readout, offset and step-speed fields, SET and jog/home/step buttons)
  for clearer manual-control visibility. Styling remains in
  `app/theme.py` under the `TransportPanel` class.

## [0.9.002] - 2026-12-24

### Changed

- Transport panel: the ACTUAL POSITION value is now larger and heavier
  (`36 px`, weight `900`).
- Raw PLC device addresses/names (for example `DM10.L`, `DM20.L`, `DM30.L`,
  `MR000`, `R200`-`R211`, `R30000`/`R33000`) are no longer displayed in
  operator-facing labels, hints, summaries, testing defaults/tooltips or
  write/test logs. Internal device constants and the optional PLC testing
  address entry remain functional.
- Transport OFFSET now reads the live PLC value as well as writing it (SET);
  STEP SPEED now reads the live PLC value as well as writing it on change.
  Live updates do not overwrite a field while the operator is editing it or
  while a write is in flight; a failed write reverts to the PLC value.

## [0.9.001] - 2026-12-24

### Changed

- Application version format is now `VX.X.XXX` with a three-digit
  zero-padded revision (`APP_VERSION = "0.9.001"`), so routine changes
  increment the revision instead of the minor version.
- Documented the repository workflow for all programmers: inspect and
  track existing repository changes before editing, update docs and
  changelog with every change, rebuild/smoke-test the EXE, then commit and
  push.

## [0.9.0] - 2026-12-24

### Added

- Working mode is read from the PLC mode lamps (`LR1`-`LR5`) whenever the
  software opens and the PLC connects; the app adopts that mode instead of
  overwriting the PLC with its default.
- Online mode tracking: `LR1`-`LR5` are polled every 400 ms while the PLC is
  connected, so mode changes made on the PLC side update the application
  state and mode buttons. Changes are logged (`Working mode read from PLC`).
- PLC CONTROLLER connects automatically at launch (default
  `192.168.1.1:8501`) so the working mode can be read when the software
  opens. Manual DISCONNECT still disarms the automatic retry.

### Fixed

- Mode writes no longer race with mode reads: polling pauses while a write
  is in flight, and a failed mode write re-reads the real PLC lamp state so
  the UI does not keep an unconfirmed selection.
- Invalid (not one-hot) PLC lamp patterns are reported to LOGS and leave
  the current mode unchanged.

## [0.8.0] - 2026-12-24

### Added

- Keyence Host Link client library now supports float formats:
  - `.F` — IEEE-754 32-bit float in two words, transferred as one signed
    32-bit `.L` field (`RD` / `WR`).
  - `.DF` — IEEE-754 64-bit double in four words, transferred as two
    consecutive signed 32-bit `.L` fields (low word first) through one
    `RDS` / `WRS` request.
- `read`, `write`, `read_many` and `write_many` accept `.F` / `.DF`
  devices and return/accept Python floats.
- Word monitor tables support `.F` / `.DF` devices by expanding them to
  raw `.L` slots and decoding the monitor reply back to floats.
- Float helpers (`encode_float32`, `decode_float32`, `encode_float64`,
  `decode_float64`, `format_float32`, `format_float64`) are exported from
  `app/plc` (`app/plc/floats.py`).
- Invalid, non-finite and out-of-range float values raise
  `KVValidationError`; `.F` / `.DF` are rejected on bit, timer/counter
  and unit-buffer paths.

### Changed

- The PLC MANUAL CONTROL transport panel now imports its float helpers
  from the updated library; `app/plc/float64.py` was removed.

## [0.7.3] - 2026-12-24

### Fixed

- Transport position (`DM10.L`), offset (`DM20.L`) and step speed
  (`DM30.L`) are **64-bit IEEE-754 doubles**, each occupying four 16-bit
  DM words (`DM10-DM13`, `DM20-DM23`, `DM30-DM33`). They are read and
  written as two consecutive signed 32-bit `.L` values in a single
  `RDS` / `WRS` request, replacing the 32-bit float handling.

## [0.7.2] - 2026-12-24

### Fixed

- Transport position (`DM10.L`), offset (`DM20.L`) and step speed
  (`DM30.L`) are treated as IEEE-754 32-bit floats: the panel now reads
  the position as a float, accepts decimal values in OFFSET and STEP
  SPEED, and encodes/decodes the float bit pattern over the `.L` device.
  Non-finite and out-of-range values are rejected with a LOGS error.

## [0.7.1] - 2026-12-24

### Changed

- Transport step speed is written to `DM30.L` when it changes.
- Transport section redesigned for clarity: a prominent position readout
  box, captioned OFFSET / STEP SPEED fields, and full-width jog / home /
  step buttons.

## [0.7.0] - 2026-12-24

### Added

- PLC MANUAL CONTROL transport panel: live transport position (`DM10.L`),
  editable offset written to `DM20.L`, editable step speed, JOG - (`R001`)
  and JOG + (`R000`) momentary buttons, TRANSPORT HOME (`R010`) and STEP
  (`R012`) 0.4 s pulses. All writes go through an ordered worker queue.

## [0.6.0] - 2026-12-24

### Added

- Automatic device connection: the contact reader connects itself whenever
  a reader is detected, the PLC and NFC reader reconnect after a lost link
  (two failed liveness checks), and the laser listener is always waiting
  from launch. Manual DISCONNECT disarms the retry. Retries are throttled
  and duplicate error messages are logged once.

## [0.5.2] - 2026-12-24

### Fixed

- PLC CONTROL: the strip is drawn in the physical direction (right to
  left) — INFEEDER (station 01) is the rightmost box, REJECTION BUFFER the
  leftmost.

## [0.5.1] - 2026-12-24

### Changed

- PLC CONTROL: stations run INFEED → REJECTION; only IDLE / GOOD / BAD
  states; the station box itself lights (no separate dot lamps).

## [0.5.0] - 2026-12-24

### Added

- PLC CONTROL page: compact card-transport station strip (12 stations,
  outfeed → infeed) with a state lamp per station (idle / active / good /
  bad), a legend, and station names on hover. Public
  `set_station_state()` / `reset_stations()` API, ready for the PLC signal
  layer.

## [0.4.0] - 2026-12-24

### Added

- PLC MANUAL CONTROL: machine mode switch. `MR000` OFF = MANUAL, ON = AUTO;
  AUTO / MANUAL buttons write the operator's choice and the current mode is
  displayed. Manual output control (buttons + ALL OFF) is interlocked to
  MANUAL mode.

## [0.3.2] - 2026-12-24

### Fixed

- PLC MANUAL CONTROL: the manual bits are `R200`–`R211` (not `MR200`–`MR211`).

## [0.3.1] - 2026-12-24

### Changed

- PLC MANUAL CONTROL: the last row of buttons is removed (12 buttons for
  OUT17–OUT28), and the manual control bits are now `MR200`–`MR211`
  instead of the output relays.

## [0.3.0] - 2026-12-24

### Added

- PLC MANUAL CONTROL page: 16 ON/OFF buttons for OUT17–OUT32
  (`R33100`–`R33115`) with the signal name over each button, ALL OFF, live
  state sync from the PLC, writes on a worker thread, and everything
  disabled while the PLC is disconnected.

## [0.2.1] - 2026-12-23

### Changed

- The bottom panel is labelled LOGS (it records every event, not only
  errors); its widget is now `LogPanel` (`app/ui/log_panel.py`).

## [0.2.0] - 2026-12-23

### Added

- Signal names for every PLC IO point on the PLC INPUT & OUTPUT page
  (inputs: EMERGENCY PB, START PB, PAUSE PB, feeder/flip/ATR/outfeeder
  sensors…; outputs: MAIN AIR, cylinders, flip sides, feeder blowing…;
  unused points are marked SPARE). The full table is in `SPECIFICATION.md`
  §3.3 and defined in `app/ui/plc_io.py`.

## [0.1.0] - 2026-12-23

First documented release: the main window with the device layer.

### Added

- Main window matching the operator sketch: 7 tabs, machine toolbar
  (INITIALIZE / START / PAUSE / FINAL / RESET / SPEED), shared ERRORS log.
- DEVICES & MODES page: PLC, laser, contact-reader and NFC cards with
  connect/disconnect and live status; five working-mode buttons.
- Device layer on worker threads:
  - PLC CONTROLLER via the Keyence KV Host Link client (`app/plc/`),
    default `192.168.1.1:8501`.
  - LASER CONTROLLER as a TCP server (default port 1000).
  - NFC READER (RapidRadio RRHFOEM04), default `192.168.1.200:9090`.
  - CONTACT READER via PC/SC (pyscard).
- DEVICES TESTING page: periodic module test runs, quick device tests
  (NFC scan/beep/info, contact reader list, PLC read), laser print test,
  and an ATR test that runs a loaded APDU script step by step.
- PLC INPUT & OUTPUT page: 32 inputs + 32 outputs with indicator lamps,
  INPUT/OUTPUT bank switch, live polling while the page is visible
  (IN: `R30000`/`R33000`, OUT: `R30100`/`R33100`).
- Mode indicator lamps on the PLC (`LR1`–`LR5`, one-hot per mode).
- Startup splash with the Techware logo and a staged loading bar.
- Single-file EXE build (`build.bat`, `CardProcessSystem.spec`) with the
  Techware icon, plus a `--smoke-test` self-check.
- Blue/green/red/grey colour language, blue-grey industrial theme, and a
  layout that fits 1366×768 without clipping.
