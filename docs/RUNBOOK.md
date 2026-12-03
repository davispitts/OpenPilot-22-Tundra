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

## Session log
- 2026-12-02 (bench): resident retarget → general TSS2.5 signer, 4/4 on bench, frame
  byte-identical to `add_mac`. Bench acceptance impossible (no `0x00F`, EPS dormant). Built
  sync-capable resident (sha `9b01e8eb`).
- 2026-12-02 (truck, later): boot-race install PROVEN on truck (engine OFF after hitting
  `conditionsNotCorrect` engine-on). Recognition (openpilot sees TOYOTA_TUNDRA) achieved;
  reverted to passive. Stage-2 oracle integration written + staged.
- 2026-12-03 (lot): env fixed (venv python + PYTHONPATH); boot-race install succeeded engine-on
  (4/4 live-freshness signing). Forced-zero op build: **EPS ACCEPTS our signed zero frames** —
  dash cleaned ~1/4s, reproducibly (acceptance PROVEN on the truck). Oracle p90 15.2ms < 23.8ms
  budget → real-time viable, no key needed. OPEN: op doesn't sustain — reverts to malfunction,
  safetyModel stuck elm327, card not crashing. Leading cause: freshness misalignment under the
  4-deep pipeline (resident freshness likely advances per-receive not per-sign → frames 2-4
  stale). NEXT (offline, from logs — not lot cycles): MAX_PENDING=1 + sign-just-in-time; confirm
  resident freshness semantics; resolve the elm327/go-active gate. carstate must NOT monitor
  0x7A9 (on-demand reply fails canValid).
