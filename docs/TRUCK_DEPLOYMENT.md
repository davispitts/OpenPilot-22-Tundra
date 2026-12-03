# Truck deployment roadmap

Moving the Tundra SecOC port from the bench to the actual truck and into a running
openpilot install on a **comma4**.

## Why the truck (not more bench)

The bench already did its job: it proved the RAM-resident signer is **cryptographically
correct** — DataID, payload, and freshness each fold into the MAC, and the assembled frame
is byte-identical to mainline opendbc `add_mac`. What the bench can't provide is a live
SecOC trip: there's no `0x00F` `SECOC_SYNCHRONIZATION` master and no "vehicle on" state, so
the bare EPS stays dormant and never acts on `0x2E4`. On the truck the car supplies all of
that for free, so the truck is the right place to validate **acceptance + actuation** — at
the cost of much higher stakes (a drivable vehicle with live steering).

## Hardware state

- **comma4** wired and installed on the truck, SSH enabled.
- Truck EPS is a **different part number** than the bench rack but **identical wiring and
  dimensions** — so the harness/mechanical side is a non-issue; only the **software** must
  be verified (see Phase 0).
- Harness intercepts the forward camera and ties openpilot into the EPS + ACC buses
  (unsupported car → custom/adapted harness; dovetails with the radar-relocation build).

## Recognition status — DONE 2026-12-02 (openpilot sees the Tundra)

The comma4 (openpilot v0.11.2, `release-mici`, opendbc in-tree) now fingerprints the truck
as `TOYOTA_TUNDRA` and builds `card` cleanly. The recipe that works, all on the device's
`/data` (survives reboots and truck power cycles):

1. **Platform present**: `device/add_tundra_platform.py` adds `TOYOTA_TUNDRA`
   (`ToyotaSecOCPlatformConfig`) to `opendbc/car/toyota/values.py` + FW to `fingerprints.py`.
2. **Force the platform** (exact-FW match wasn't landing): append to `launch_env.sh`
   (sourced at boot via `launch_openpilot.sh` → `launch_chffrplus.sh`):
   ```
   export FINGERPRINT="TOYOTA_TUNDRA"
   export SKIP_FW_QUERY="1"
   ```
3. **Torque donor** (else `card` crashes `KeyError: <CAR.TOYOTA_TUNDRA>` in `get_std_params`):
   add to `opendbc/car/torque_data/substitute.toml`:
   ```
   "TOYOTA_TUNDRA" = "TOYOTA_RAV4_PRIME"
   ```
   (same pattern Sienna 4th gen uses — same TSS2.5 SecOC class). Now baked into
   `add_tundra_platform.py`.

Verify: `strings /data/log/swaglog.* | grep -o '"safetyModel": "[a-z0-9]*"' | tail -1`
→ `toyota` once it's up; `elm327` means `card` crashed (grep the `card.launcher` traceback).

## ⚠️ DO NOT clear the dashcam gate except at the lot with the signer live

`opendbc/car/toyota/interface.py` sets `ret.dashcamOnly = is_release` for SecOC cars — on a
release build this keeps openpilot **passive** (recognized, logging, NOT touching the truck).
That passive state is the correct resting state between now and the lot.

**Flipping it to active (`dashcamOnly = False`) makes the panda seize the forward camera**
(LKA/LTA/PCS/auto-high-beam all live on `0x2E4`/`0x131` from that one camera). With no valid
signed replacement in the path, those ECUs lose their input and the dash throws **LTA /
pre-collision / headlight malfunctions** (observed 2026-12-02; cleared by reverting + a key
cycle). Going active is therefore **only** valid when: signer installed + signing live, the
camera hand-off handled, truck parked at the lot in daylight. Never a driveway change.

Revert to safe/passive = comment out the two `launch_env.sh` exports and set line 37 back to
`ret.dashcamOnly = is_release`, reboot, key-cycle the truck.

## Phase 0 — verify the truck EPS software (MANDATORY, different PN)

A different assembly PN very likely means a different application binary, so the resident we
built for `8965F3401200` / cal `8A3113405000` may not resolve against it.

1. Over UDS on the EPS channel (`0x7A1`, same path `bench/install_signer.py` uses), read the
   EPS **SW-version** and **calibration** identifiers.
2. Compare to `8965F3401200` (CPU11) / `8965F3402200` (CPU12) and cal `8A3113405000`.
   - **Same software** → the existing resident + resolver target it as-is. Proceed.
   - **Different software** → pull that PN's CUW firmware, decrypt (`crypto/decrypt_cuw.py`,
     private repo), resolve the resident against its `Application.bin`, and patch its
     secondary SW-ID. No live dump of the truck rack is required.

Do this read-only step first; it decides whether Phase 1 reuses the current payload or needs
a re-resolve.

## Phase 1 — openpilot fork (offline/software)

Model the Tundra on the existing TSS2.5 SecOC path (RAV4 Prime family):

- **carstate**: read `0x00F` (`TRIP_CNT`/`RESET_CNT`), steering angle/torque, cruise state.
- **carcontroller**: `create_steer_command` (0x2E4) + `create_lta_steer_command_2` (0x131)
  (+ ACC), with the MAC produced by the **resident round-trip** (`opendbc/tss3_signer.py`
  `SignerTransport`), not `add_mac`. Frame assembly is already proven identical to `add_mac`.
- **panda safety model** for the Tundra: steer torque + rate limits, RT/counter checks. This
  is the real guardrail once it moves — treat it as load-bearing, not a formality.
- **runtime resident injection**: at every ignition-on, before engage is allowed, openpilot
  runs the boot-race install over the panda, verifies the `0x777→0x7A9` oracle signs, then
  proceeds. RAM-only → re-injects each drive. If injection fails, fall back to **stock
  manual steering for that trip** (fail-safe), never to a degraded/unsafe state.

## Phase 2 — deploy to the comma4

- Deployment is **git-based**: push the fork branch to the repo; the comma4 runs openpilot
  from a checkout of that branch.
- **SSH** is for installing the fork on-device, running the resident-injection, and live
  debugging (CAN traces, logs).
- Remote-push reachability from this session is network-dependent (cloud side is limited to
  package registries + GitHub; the Mac bridge does SSH only if the account allows it and the
  comma4 is reachable from the Mac's network). If neither path reaches the device, the comma4
  pulls the fork itself over its own connection. Pipeline is built to work either way.

## Phase 3 — truck bring-up, STATIC (parked; then wheels off the ground)

This is where the one genuine unknown gets answered.

1. Install the resident on the truck EPS (ignition cycle) and confirm the oracle signs **with
   the live `0x00F` freshness present**. **Validate `msg_cnt` / receive-counter alignment** —
   whether the resident's freshness counter matches what the EPS expects on the receive side
   for `0x2E4`. The bench could not test this; it is the make-or-break item.
2. Send signed `0x2E4` with `STEER_REQUEST=0` / **zero torque**; confirm the EPS **accepts**
   (no SecOC DTC, factory LKA behavior unaffected). Acceptance proven, zero motion.
3. **Wheels off the ground / on stands**, small torque with conservative limits; confirm the
   motor actuates, tracks the command, and stops instantly on override.

## Phase 4 — moving, controlled

Empty lot, low speed, conservative torque/rate limits, **hands-on, instant disengage**.
Validate lateral tracking, fault behavior, and that override/disengage cleanly return control.
Only after this is boringly repeatable: incremental speed, then road.

## Hard safety gates

1. **`msg_cnt`/freshness alignment** — proven static (Phase 3.1) before anything turns.
2. **Fail-safe fault behavior** — a resident bug or bad stream mid-drive must degrade to
   stock manual steering, never to unexpected torque. Prove the fault/override path statically.
3. **Off public roads** until Phase 4 is repeatable and disengage is trustworthy.
4. Panda safety limits are the backstop and are validated, not assumed.

## Rate + failsafe — resolved by the spanconstant5/openpilot TSS3 reference

That fork runs a key-less on-ECU signer in production (TSS3 Corolla/Camry/Crown). The
Tundra is TSS2.5 (0x2E4/0x131, not their CONTROL_REQUEST), but the architecture answers
two things we had open (see `opendbc/TUNDRA_CARCONTROLLER_PATCH.md`):

- **Rate: the oracle is fast enough — no key needed.** Their signer is 17ms p50 / 32ms
  p99; they hide it with a 4-deep pipeline (one publish + one new sign per control frame),
  never blocking. At the Tundra's lower steering cadence the margin is wider. Our
  `opendbc/tundra_oracle_signer.py` now implements this (`PipelinedOracleSigner`).
- **Failsafe is layered:** openpilot disengages (`signerUnavailable` → IMMEDIATE_DISABLE)
  if no valid signed response in ~90ms; the panda re-forwards the stock camera's steering
  command if openpilot goes silent ~100ms (degrade to stock, restart angle limit from
  measured, no jump); the brake-ECU VMC latches a fault at ~1s. "Fail to stock, never to
  unsafe" — exactly our Phase-1 requirement, now with concrete timings to implement.

## Open questions

- `msg_cnt` receive-counter alignment per DataID (0x2E4 vs 0x131) — Phase 3 acceptance test.
- Measured resident round-trip latency on the real bus (acceptance test prints p50/p90);
  pipeline tolerates 17–32ms, not 80ms tails — confirm we're in band.
- Re-injecting a RAM resident into a safety ECU every ignition is novel — confirm timing
  (inject + verify before engage) and the fail-safe when it doesn't take.
- Road-legality / insurance implications — owner's responsibility; validate off-road.
