# Bench signing test — Tundra resident  (ready-to-run)
Goal: prove the EPS ACCEPTS an openpilot-format 0x2E4 that the RAM-resident signs.

## LIVE VIEWER (cabana) — open this first to watch everything
# one click: Desktop > "Cabana (Tundra bench)"   OR:
bash ~/secoc-tundra/start_cabana.sh
#   -> decodes 0x2E4 (STEER cmd + AUTHENTICATOR), 0x262 (LKA state), 0x0F (SecOC sync) live.
#   Watch the AUTHENTICATOR field on 0x2E4: 0 before the resident signs, nonzero after.

Motor can stay UNPOWERED for this (we're testing SecOC acceptance, not motion).
VM paths. Two python envs: ~/can (bench tools) and openpilot/.venv (the sender, has opendbc).

## Recipe reminders (from notes)
- can0 CLASSIC 500k, txqueuelen 4096, NO one-shot, NO mid-session reset.
- Race = launch spammer FIRST, then FULL ~15s rack power disconnect.
- Recover a wedged/limp rack: REPLUG the CANable + power drain. Software reset won't.

## STEP 0 — bring up CAN
sudo ip link set can0 down; sudo ip link set can0 type can bitrate 500000; sudo ip link set can0 txqueuelen 4096; sudo ip link set can0 up

## STEP 1 — CONTROL (stock rack, NO resident): expect REJECT
# fresh rack, no resident installed:
/home/parallels/openpilot/.venv/bin/python ~/secoc-tundra/tundra_steer_sender.py --interface can0 --duration 6
#   -> expect NEW DTC / reject (the EPS has no valid MAC). Note the DTC(s).
# then power-cycle the rack to clear.

## STEP 2 — install the resident
cd /home/parallels/secoc-tundra
~/can/bin/python install_resident.py     # launch, then FULL 15s rack power cycle when it says so
#   -> wait for "ECU STREAMING after install"; resident is now live in RAM.

## STEP 3 — SIGNED run (resident live): expect ACCEPT
/home/parallels/openpilot/.venv/bin/python ~/secoc-tundra/tundra_steer_sender.py --interface can0 --duration 6
#   -> expect NO new DTC (">>> ACCEPTED"). THAT is the signing working.
#   Compare DTC delta + 0x262 values vs STEP 1.

## Reading the result
- STEP 1 shows a new SecOC fault, STEP 3 shows none  => resident signing CONFIRMED.
- Both reject                                          => resident/freshness issue (see kai item A / freshness protocol).
- Both accept                                          => EPS isn't SecOC-checking 0x2E4 on an isolated bench; need vehicle context or motor power to judge.
- 0x0F ABSENT warning is OK; note it and tell Claude -- may mean the resident manages its own freshness.

## After
- Power-cycle to revert the resident (RAM-only).
- For motor response you'll later power the motor + may need vehicle-speed sim; that's the NEXT test.

## *** CORRECTION 2026-12-01: the resident is a SIGNING ORACLE (0x777 -> 0x7A9), not an in-place 0x2E4 signer ***
# The real signing test is the oracle round-trip. Use THIS instead of tundra_steer_sender.py:
#
# After install_resident.py (resident live):
~/can/bin/python ~/secoc-tundra/tundra_oracle_test.py --interface can0 --count 5
#   SIGNED OK (0xC9 response, status 0, nonzero MAC28)  => resident signing CONFIRMED.
#   no 0xC9 response                                     => resident not installed / 0x777 not reaching the ring.
#   responses but status!=0                              => freshness/command5 issue; capture and we diagnose from source.
# Freshness is sourced from the EPS (auth_trip/auth_reset) + the resident's own counter -- openpilot supplies none.
# NOTE: tundra_steer_sender.py (zero-MAC 0x2E4) was built on the wrong model and is superseded by this.

## 2026-12-01 BREAKTHROUGH — resident signs + 0x08A encoding confirmed
- Resident SIGNS on bench (install_signer.py proven flow): 8/8 and 5/5 valid MACs.
- Built from kai ghidra_rh850 current source + Tundra resolver port (3 prologue-variant patches
  F181-callback/boot-handoff/0x777-rule + secondary SW-ID @0x17DC0) resolved from CUW Application.bin.
  Old v1 payload (identical resolved ABI) did NOT arm -> fix was the current resident source.
- opendbc SignerTransport committed (bfc1f90e, tundra-port) + bench-proven (5/5).
- 0x08A CONTROL_REQUEST encoding CONFIRMED (Camry layout; verified on Tundra via always-zero bytes
  B0:B2/B15/B27 AND B7 checksum reproducing SAFE[7]=0x47): 32B CAN-FD, auth=B0:B27 + MAC=B28:B31;
  angle s16 BE @B18:B19 ~0.00100012 rad/count; req ID B21[5:0]; assist gain B24 x0.01;
  B7=(0x8A+8+sum(B0..B6))&0xFF. Encoder control_request.py verified vs SAFE.
- NEXT: cross-check vs comma ref (kai); motor-UNPOWERED 0x030 B20:B21 tracking test
  (needs rack+resident live + can0 CAN-FD + correct 0x08A bus). Do NOT motor-test until confirmed.
