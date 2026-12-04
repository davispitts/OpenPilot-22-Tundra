# Tundra on-truck RUNBOOK — the proven procedures (READ FIRST each session)

Hard-won, from real in-truck sessions. Do not re-derive these live. Update after every session.

## Environment on the comma (why scripts fail if you skip this)
- Interpreter: **`/usr/local/venv/bin/python`** (bare `python` is NOT on PATH in a detached
  `nohup` shell; op's interactive env had it, nohup doesn't).
- Imports need: **`export PYTHONPATH=/data/openpilot:/data`** — `panda` lives under
  `/data/openpilot`, our `tss3_signer`/scripts under `/data`. Python puts the *script's* dir
  (`/data`) on sys.path, NOT your `cd`, so without PYTHONPATH `from panda import Panda` fails.
- Verify before any detached run (does NOT need op stopped, SSH stays up):
  `PYTHONPATH=/data/openpilot:/data /usr/local/venv/bin/python -c "import panda, tss3_signer; print('OK')"`
- Stopping openpilot kills the ssh.comma.ai cellular relay. Any step that stops op must be a
  detached script that logs to `/data/*.txt` and reboots; reconnect after and read the file.
- Stop op cleanly: `sudo pkill -f pandad; tmux kill-session -t comma; pkill -f manager; sleep 5`.

## Resident is RAM-only
Lives in EPS RAM; wiped on **EPS power loss** (truck fully off). A comma reboot does NOT wipe
it (EPS stays powered). So: reinstall needed after any truck power-cycle; but you can reboot the
comma freely between install and test as long as the truck stays powered.

## Boot-race install (THE procedure — engine ON is fine, PROVEN)
Engine RUNNING works — we did the full install engine-on last night. (Earlier
`conditionsNotCorrect`/timeouts were **busy-bus response loss**, fixed by the RX-drain already
in `install_signer_comma.py`, NOT the engine state. Do not force engine-off.)

1. Truck running (engine on), Park, brake. Comma powered, SSH up, op running.
2. Launch install-only, detached (uses the env fix above):
   `sudo nohup bash /data/run_install.sh bootrace-full >/dev/null 2>&1 & disown`
   (run_install.sh sets `PY=/usr/local/venv/bin/python` and `export PYTHONPATH=/data/openpilot:/data`
   — that was the only real bug on 2026-12-03.)
3. Wait ~15s. The installer arms and spams `10 03` (window 150s), logging
   `>>> BOOT RACE armed … <<<` to `/data/install_out.txt`.
4. **Catch the boot race by restarting the truck** — full key/engine cycle (off → start) so the
   EPS reboots. It's finicky; expect to restart several times until the racer catches the fresh
   boot (`FRESH BOOT (…ms gap) -> fired 10 02`). The comma stays powered through a restart
   (standby), so the spamming script keeps running across cycles.
5. If the 150s window lapses before it catches, relaunch (step 2) and keep restarting.
6. It reappears → re-session → SA → upload → verify → reboots the comma to restore SSH.
   Reconnect, `cat /data/install_out.txt`. **Success = `uploaded + verified` and `STATE … ok=True`.**

## SA / security access
AES: key = AES_ECB_enc(AES_ECB_dec(SECRET, zeros), seed), SECRET=`f05f36b7d78c03e24ab4faef2a57d044`.
SA flakiness on a busy bus is handled by retrying with a fresh seed each attempt.

## Acceptance (open — the sequencing tension to solve, do NOT rush)
- The EPS only *acts on / SecOC-checks* a received `0x2E4` when the **`0x00F`
  SECOC_SYNCHRONIZATION** trip is live. On the bench nobody sends `0x00F` → EPS dormant → no
  accept/reject signal (proven last night: zero differential, no DTC on tampered).
- On the truck, `0x00F` is live **only with the engine running** — but engine running =
  **steering motor powered** (assist active), so a signed `STEER_REQUEST=1`+torque CAN move the
  wheel. That's the tension: acceptance needs engine-on (sync live), but engine-on means the
  motor is live.
- Safety rule (keep): prove accept/act with the **motor unpowered** before any powered motion,
  and **never guess** torque/angle encoding — use mainline `create_steer_command` /
  `create_lta_steer_command_2` verbatim. Zero-torque / `STEER_REQUEST=0` is the safe probe but
  may read as "no reaction" because nothing was requested.
- Intended observable last night: `0x030` B20:B21 tracking (present on the live car, absent on
  the bench). DTC (`19 02`) valid-vs-tampered is the decode-free fallback.
- TODO next session: decide the safe acceptance setup on the live car (engine-on for sync) that
  still bounds motor actuation — e.g., wheels-up, or a mechanical/again current-limit margin,
  or accept zero-torque DTC-only as sufficient. Don't improvise this at the lot.

## Tundra CAN map (PROVEN from parked P→R→N→D→P capture, 2026-12-03)
The 2022+ non-hybrid Tundra does NOT use standard Toyota gear addresses. From gearcap.txt
(1Hz payload capture, gear choreography P→R→N→D→P, wheel bumped in first 8s):
- **GEAR = 0x3BF (959), byte0, ONE-HOT**: `0x80`=Park `0x40`=Reverse `0x20`=Neutral `0x10`=Drive.
  Clean 5-segment step, returns to Park. Full msg is distinct-every-frame (bytes 3-7 = counter),
  which is why it hid among the "always changing" addrs. DBC: `BO_ 959 TUNDRA_GEAR` /
  `SG_ GEAR : 7|8@0+`, `VAL_ 959 GEAR 128 "P" 64 "R" 32 "N" 16 "D"`. Bit-extract verified = byte0.
- **STEER ANGLE = 0x25 (37) = STANDARD Toyota STEER_ANGLE_SENSOR, PRESENT & normal** (centered at
  rest, swings ± on wheel turn). Mirrored in 0x371 b2-3, 0x260 b3-4, 0x131 b2-3. So angle already
  parses in stock — angle was never the blocker.
- GEAR_PACKET (0x3BC/956) and GEAR_PACKET_HYBRID (0x127/295) are BOTH absent on this bus. Reading
  either returns a constant 0 → VAL 956 maps 0→"D" → op silently thought it was in Drive while parked.
  (This is why the earlier "read GEAR_PACKET" fix did nothing — 0x3BC never arrives either.)
- Wheel speeds (0xaa) not confirmable from a parked capture (speed=0, no change). Verify when moving.

## elm327 gate — CODE-TRACED (f7db927), 2026-12-03
Panda boots in **ELM327** (pandad `updateMultiplexingMode`) and only switches to toyota safety when
`setSafetyMode` runs, which needs `ControlsReady` param. Chain:
- pandad `fetchCarParams`: needs `FirmwareQueryDone` (set in card init) AND `ControlsReady`.
- `ControlsReady` set in card.py `controls_update`, which runs only when `not CP.passive and initialized`.
- `initialized` clears `selfdriveInitializing` — but selfdrived **times out to initialized after 6s**
  regardless of canValid (`timed_out = frame*DT_CTRL > 6`). So canValid is NOT the elm327 gate.
- Therefore **stuck-elm327 ⟺ CP.passive == True.** For the Tundra:
  `passive = (not OpenpilotEnabledToggle) or dashcamOnly or (CI.CC is None)`.
  dashcamOnly=False (our interface patch), CC exists → **prime suspect = OpenpilotEnabledToggle OFF**,
  or the interface patch not actually active at runtime (cached CP). secOcRequired=False skips the key
  block entirely, so the key is NOT the gate. car_recognized = brand!='mock' = True (brand="toyota").
- **Read-only diagnostic (no flash/restart, runs while op up):** `device/diag_elm327.py` dumps
  OpenpilotEnabledToggle / dashcamOnly / passive / safetyModel / Tundra gear wiring / card liveness.
  Run it BEFORE the next flash so we fix the real gate, not guess.

## Signer path through openpilot — ROOT CAUSE FOUND (2026-12-03 eve)
After the gear fix got op onto **toyota safety** (left elm327), the live bus (diag_signer_path.py)
showed op sending the stock **unsigned 0x191** LTA and **zero** signed 0x2E4/0x131 and **zero**
0x777 oracle requests. Root cause, confirmed in panda safety source (opendbc/safety/modes/toyota.h):
**0x777 is NOT in `TOYOTA_COMMON_SECOC_TX_MSGS`** (only 0x2E4/0x131/0x343). The panda tx-safety
drops every non-whitelisted address, so openpilot's oracle requests never leave the panda →
resident never answers → no signed frames. (The standalone install_signer_comma.py signs fine
because it opens the panda raw, bypassing car safety; the in-op path is gated.)
- FIX: whitelist 0x777 in the panda Toyota SecOC tx safety, then REBUILD + reflash the panda fw.
  `device/patch_panda_safety.py` does the targeted on-device edit (idempotent, backup, version-robust
  — inserts into the macro, doesn't overwrite the file). Then `cd /data/openpilot/panda && scons -j4`
  and `sudo reboot` (pandad auto-flashes when the fw signature changes). Dev-signed fw is accepted by
  comma pandas and DFU-recoverable (panda/board/recover.py) — not a brick risk.
- OPEN: needs arm-none-eabi-gcc ON THE COMMA (can't build in the cloud container — proxy blocks the
  Ubuntu toolchain mirror). If `scons` says the compiler's missing, we build the fw elsewhere and ship
  panda_h7.bin.signed to /data/openpilot/panda/board/obj/ then reboot.
- Signer pipeline itself is correct (step() issues 0x777 reqs when pending<MAX_PENDING=4); not the bug.
- relayMalfunction/controlsMismatch/canError seen alongside are downstream of blocked tx + the
  disengaged forwarding state; re-check after 0x777 is whitelisted and signed frames actually flow.

## 2026-12-03 night — FULL openpilot-side integration PROVEN; only EPS SecOC freshness remains
The entire op→panda→bus path now works end to end. Chain of fixes (each proven on the truck):
1. GEAR 0x3BF one-hot (TUNDRA_GEAR) → op leaves elm327, reaches toyota safety (ControlsReady, passive=False).
2. relayMalfunction blocked ALL tx (safetyTxBlocked climbing, every tx echoed src 0xC0=REJECTED). Cause:
   stock radar sends ACC 0x343 + ACC_CONTROL_2 0x183 on bus 0; with op LONGITUDINAL on, those are
   check_relay=true (SECOC_LONG tx list), but the comma relay only isolates the CAMERA not the radar.
   FIX: interface.py sets openpilotLongitudinalControl=False for the Tundra (lateral-only) → STOCK_LONGITUDINAL
   safety flag → panda uses SECOC (non-long) tx list where 0x343 is check_relay=false, 0x183 absent →
   relayMalfunction clears, tx accepted (src 0x80). param went 2121→2633.
3. panda tx-safety dropped our 0x777 oracle requests (not whitelisted). FIX: device/patch_panda_safety.py
   adds 0x777 to TOYOTA_COMMON_SECOC_TX_MSGS; rebuild `cd /data/openpilot/panda && scons -j4`; reboot →
   pandad auto-flashes (dev-signed, accepted on the cuatro panda, DFU-recoverable). Confirmed running via
   flash_panda_now.py (running sig == board/obj binary). The comma HAS arm-none-eabi-gcc (13.2).
4. SIGNED FRAMES NEVER PUBLISHED even with 0x7A9 coming back. Cause: CANParser ONLY decodes messages in
   its list (parser.py: state=message_states.get(addr); None→continue). 0x7A9 was deliberately kept OUT →
   cp.vl_all['SIGNER_RESPONSE'] always empty → signer never fed → no publish. FIX: carstate get_can_parsers
   appends ('SIGNER_RESPONSE', float('nan')) for the Tundra — NaN freq = ignore_alive=True so it's decoded
   WITHOUT gating canValid (MessageState.valid() returns True immediately when ignore_alive). The prior
   "don't add it" note was WRONG (its premise 'all DBC msgs are parsed' is false).
5. RATE: the oracle signer must emit all 4 request fragments in ONE control frame (not one-frag-per-frame,
   not a serialized arbiter — both were my unfounded caution). The carcontroller already appends each
   signer's 4 frags as a consecutive block so they don't interleave; the resident reassembles one request
   at a time fine. Result: signed 0x2E4 ~98Hz, 0x131 ~45Hz, 0x7A9 ~145Hz, 0x777 ~596Hz — in the EPS budget.

DEPLOY MECHANICS (fast, no full reinstall): overwrite the single changed file under
/data/openpilot/opendbc/car/toyota/ (carstate.py / interface.py / tundra_oracle_signer.py) via
`curl <raw pinned to COMMIT SHA> -o <path>` then `sudo reboot`. ALWAYS pin the raw URL to the commit SHA —
raw.githubusercontent.com caches `main` ~5 min and will serve stale files. STOCK_LONGITUDINAL + the safety
param are applied at boot (no reflash); the 0x777 whitelist needed the one panda reflash (done).

THE REMAINING WALL (2026-12-03 end state): EPS power-steering malfunction light STAYS ON even though signed
0x2E4/0x131 flow at full rate (src 0x80 accepted by panda), resident responds status=0 at 145Hz, and
SECOC_SYNCHRONIZATION 0x00F IS live on bus 0 (payload e.g. 8124045d1f69f9fb). So the EPS receive-side SecOC
verifier is REJECTING our MACs → the resident's freshness does not match the EPS's expected RECEIVE freshness
for 0x2E4/0x131. This is a RESIDENT-FIRMWARE issue (Tundra freshness-state retargeting), the deep acceptance
question the bench could never test (no 0x00F there). NEXT SESSION, offline-first:
  - Read EPS SecOC DTCs (UDS 19 02) to confirm reject reason = MAC/freshness vs other.
  - Read the resident state via SID 0x23 (decode_state in kai ram_runtime/tss3_request_signer.py):
    freshness_initialized (raw[31]==1?), freshness_trip/reset/message, last_fv4 — compare to the live 0x00F
    trip/reset on the bus. If freshness_initialized is false or trip/reset mismatch → resident isn't syncing
    to the EPS receive counter.
  - Confirm the Tundra auth_trip/auth_reset state addresses (derived @0xFEBE5AB4/5AB8) with kai — a wrong
    freshness-state address makes every MAC verify-fail on the EPS receive side even though the resident
    returns status=0 (status 0 = "I signed", NOT "the EPS will accept").
  - Compact 1-frame request codec (functional-compact1) exists in kai's host — a resident rebuild option to
    cut 0x777 bus load 4x if ever needed; NOT the current blocker (rate is already fine).
All openpilot-side code is in device/forced_zero/ (carstate/interface/carcontroller/tundra_oracle_signer/
tss3_signer/signer_response.dbc) + install_forced_zero.py. Diags: diag_elm327 / diag_bus / diag_signer_path /
diag_panda_state. Resident is RAM-only (re-boot-race after any truck power-off).

## 2026-12-03 night (cont.) — EPS blocker is DUAL-CPU System 2, NOT SecOC (crypto works)
With the full signed stream live (0x2E4 ~98Hz / 0x131 ~45Hz, src 0x80 accepted by panda, resident
status-0 @145Hz, 0x00F sync live), the EPS power-steering light stays on. Read the EPS DTCs (UDS 19 02
under ELM327, op stopped) and decoded them against kai's fault contract
(data/generated/corolla_hf_fault_state_contract.json). RESULT — none are SecOC/MAC/freshness:
  - C15E3-A2  status 0xa9 (testFailed+confirmed+failedSinceClear+WARNING LIGHT) =
    "Power Steering Control Module Processor (SYSTEM 2) — System Voltage Low"  <-- the active fault
  - C1511-87 (Torque Sensor A, Missing Message), C1511-62 (Torque Sensor A, Signal Compare Failure),
    C151A-17 (Torque Sensor A Supply Voltage, Above Threshold) — all status 0x10 (not-complete-since-clear)
  - U023A-87 confirmed = camera (Image Processing Module A) lost comm = EXPECTED (we cut the camera);
    matches the RAV4 Prime field report exactly.
  - 14 FF FF FF clear REFUSED: NRC 0x22 (conditionsNotCorrect) — won't clear under current conditions.
KEY: the Tundra EPS is genuinely TWO CPUs (8965F3401200 = System 1, 8965F3402200 = System 2; T-0035-22.cuw
per SECOC-074 ships both images, each with its own 4KB EraseRoutine @FEBF0000). We installed the resident
on System 1. The active fault is on SYSTEM 2 — the CPU we never touched. On the bench this never appeared
because the motor was unpowered ("CPU2 redundancy not tripping" was a noted bench success); on the truck
with the engine running + motor live, System 2 is active and faults. So the remaining wall is the
DUAL-CPU / CPU2 cross-check (a known-open project item: "solve dual-CPU CPU2 flash + recovery"), NOT the
signing. Leading hypotheses: (a) boot-race programming-session + power-cycling left System 2 unrecovered;
(b) System 2's lockstep/cross-check of System 1 trips once System 1 runs our resident + op steering with
the motor live. Note CORR (kai) says R7F701381 = one functional G3M core + a lockstep checker — reconcile
"two CPU images" (T-0035) vs "one core+lockstep" (CORR-??): clarify whether System 2 is a separate
programmable CPU or the lockstep checker. NEXT: read System 2 directly if it has its own diag addr; study
the System1<->System2 cross-check / health-monitor in kai's firmware; determine if a clean single power
cycle recovers System 2 (but that wipes the RAM resident -> reinstall), or if a System-2-side component /
health-check handling is needed. Diags added: device/diag_freshness.py (resident state needs programming
session -> NRC 7f in default; use after boot-race), device/diag_clear_dtc.py. EPS state read: SID 0x23 @
0xFEBFF9F0 only works in the programming session (that's why it NRC 7f'd fresh).

## Session log
- 2026-12-02 (bench): resident retarget → general TSS2.5 signer, 4/4 on bench, frame
  byte-identical to `add_mac`. Bench acceptance impossible (no `0x00F`, EPS dormant). Built
  sync-capable resident (sha `9b01e8eb`).
- 2026-12-02 (truck, later): boot-race install PROVEN on truck (engine OFF after hitting
  `conditionsNotCorrect` engine-on). Recognition (openpilot sees TOYOTA_TUNDRA) achieved;
  reverted to passive. Stage-2 oracle integration written + staged.
- 2026-12-03 (analysis): cracked the parked CAN capture. GEAR = 0x3BF b0 one-hot (P80/R40/N20/D10);
  ANGLE = standard 0x25 (present, not the blocker). Wrote + tested TUNDRA_GEAR DBC (bit-extract =
  byte0, VAL verified) and pointed forced_zero carstate at TUNDRA_GEAR instead of the absent
  GEAR_PACKET. Code-traced the elm327 gate to CP.passive (toggle/dashcam), NOT the key or canValid;
  built read-only diag_elm327.py to pin it before the next flash. spanconstant5 SIGNER_START.md read:
  it's a passive TSS3 capture/enrollment tool (CONTROL_REQUEST 0x08A), not signer integration.
- 2026-12-03 (lot): env fixed (venv python + PYTHONPATH); boot-race install succeeded engine-on
  (4/4 live-freshness signing). Forced-zero op build: **EPS ACCEPTS our signed zero frames** —
  dash cleaned ~1/4s, reproducibly (acceptance PROVEN on the truck). Oracle p90 15.2ms < 23.8ms
  budget → real-time viable, no key needed. OPEN: op doesn't sustain — reverts to malfunction,
  safetyModel stuck elm327, card not crashing. Leading cause: freshness misalignment under the
  4-deep pipeline (resident freshness likely advances per-receive not per-sign → frames 2-4
  stale). NEXT (offline, from logs — not lot cycles): MAX_PENDING=1 + sign-just-in-time; confirm
  resident freshness semantics; resolve the elm327/go-active gate. carstate must NOT monitor
  0x7A9 (on-demand reply fails canValid).
