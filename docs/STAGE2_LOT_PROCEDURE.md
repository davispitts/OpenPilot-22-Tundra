# Stage 2 — empty-lot bring-up procedure

Daylight, empty lot, truck **parked**, engine on, hands clear of the wheel, room around
the truck. This is the first time the resident and openpilot touch the steering path, so
every step is gated and reversible. Nothing here commands torque until the acceptance
test passes and you've seen the rack sit still with your own eyes.

Prereqs: recognition recipe applied (see `TRUCK_DEPLOYMENT.md`), resident payload on the
comma at `/data/payload.bin` (sha `9b01e8eb90c9f346`), SSH to the comma working.

## Step 0 — park & confirm
- Truck in Park, parking brake, engine on, open area, nobody near the wheel.
- Leave openpilot **passive** (dashcam gate NOT cleared) for this entire step set. The
  acceptance test does not use openpilot; it's a standalone bounded injector.

## Step 1 — install the resident (RAM-only, reverts on power cycle)
```
sudo RESIDENT_PAYLOAD=/data/payload.bin ./device/run_install.sh bootrace-full
```
Proven flow: boot-race → SA → upload → verify → 4/4 signed. If it doesn't take, power-cycle
the truck (wipes RAM, back to stock) and retry. Do not proceed without a clean install.

## Step 2 — UNPLUG the forward camera (sole-sender)
The camera also sends `0x2E4`. For a clean accept/reject signal the EPS must hear `0x2E4`
only from us. Unplug it. (Truck's own LKA is off while unplugged — fine, parked.) This also
removes any dueling-sender ambiguity and is why Step 3 is unambiguous.

## Step 3 — zero-torque acceptance test (NO motion)
```
RESIDENT_ASSUME_LIVE=1 python3 device/acceptance_test_zero_torque.py \
    --camera-unplugged --i-confirm-parked
```
What it does (all at torque=0, request bit off — the rack is commanded to do nothing):
- signs 64 zero-torque `0x2E4` frames via the resident and prints **oracle latency** (min/
  med/max/p90) vs the 42Hz budget;
- injects valid signed frames, reads EPS DTCs (`19 02`); then injects tampered-MAC frames,
  reads DTCs again; compares.

**Watch the wheel. It must not move.** If it so much as twitches, kill it (Ctrl-C), power-
cycle the truck, and tell me — that means a "zero" assumption is wrong and we stop.

### Interpreting Step 3
- **ACCEPTED** (tampered sets DTCs, valid doesn't) → the EPS verifies and accepts our
  resident's MAC. Signing is proven end-to-end on the receive path. 
- Check **latency p90 vs 42Hz budget** line:
  - comfortably under → live steering via the oracle is plausible; proceed to Step 4.
  - marginal/over → resident is a proven signer but not a real-time one; **do not** proceed
    to live steering. Options in `opendbc/TUNDRA_CARCONTROLLER_PATCH.md` (leaner round-trip,
    angle-hold only, or pursue the key). Stop here for the day.
- **INCONCLUSIVE / FAIL** → stop. Recheck camera unplugged, `EPS_BUS`, resident status.
  No torque until acceptance is unambiguous.

## Step 4 — small bounded torque (ONLY if Step 3 ACCEPTED + latency ok)
Not scripted yet by design — this is the first real actuation and we build it together once
Step 3 is green, so the torque cap, rate limit, and instant-abort are set with eyes on the
measured behavior. Shape when we get there:
- wheels still (parked) first; tiny torque cap (a few % of `STEER_MAX`), hard rate limit,
  dead-man abort, hands on the wheel;
- confirm the rack nudges, tracks the command, and **releases instantly** on override;
- only then wheels-rolling at walking pace in the lot.

Do not jump to Step 4 from Step 3 solo. Ping me with the Step 3 output first.

## Revert to stock at any time
- Power-cycle the truck → resident gone (RAM-only), EPS bone-stock.
- Plug the camera back in → stock LKA/PCS/AHB restored.
- openpilot was never made active, so nothing to undo there.
