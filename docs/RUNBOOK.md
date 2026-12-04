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
