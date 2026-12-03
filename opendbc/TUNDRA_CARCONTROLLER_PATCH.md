# Tundra carcontroller SecOC patch (key-less oracle signing)

Stage 2 control wiring: replace the two key-based `add_mac` calls in the mainline
Toyota carcontroller with our resident oracle. **Do not apply/enable this until the
zero-torque acceptance test passes** (`device/acceptance_test_zero_torque.py`) and the
empty-lot procedure (`docs/STAGE2_LOT_PROCEDURE.md`) is being followed.

## Where mainline signs (opendbc/car/toyota/carcontroller.py)

```
 8:  from opendbc.car.secoc import add_mac, build_sync_mac
73:  self.secoc_lka_message_counter = 0
137: steer_command = add_mac(self.secoc_key, trip, reset, self.secoc_lka_message_counter, steer_command)
160: lta_steer_2   = add_mac(self.secoc_key, trip, reset, self.secoc_lta_message_counter, lta_steer_2)
```

`self.secoc_key` is loaded from the `SecOCKey` param. We have no key, so those calls
can't run. We substitute the oracle, which carries the EPS's own key.

## The swap

Construct an oracle MAC source once (carcontroller `__init__`), from a `SignerTransport`
bound to the panda's CAN send/recv on the EPS bus:

```python
from tundra_oracle_signer import AsyncOracleMac           # non-blocking (see note)
from tss3_signer import SignerTransport
# send_one(addr, data) / recv()->[(addr,data)] over the same bus the EPS is on
self.oracle = AsyncOracleMac(SignerTransport(send_one, recv))
```

Then, in `update()`, instead of blocking the 100Hz loop on a round-trip, submit the
freshly-built command and send the newest signed frame that is ready:

```python
# LKA (0x2E4)
steer_command = toyotacan.create_steer_command(self.packer, apply_torque, apply_steer_req)
if self.CP.flags & ToyotaFlags.SECOC.value:
    self.oracle.submit(steer_command)                     # non-blocking
    signed = self.oracle.latest(STEERING_LKA, max_age_s=0.03)
    if signed is not None:
        steer_command = (steer_command[0], signed, steer_command[2])
    else:
        steer_command = None                              # HOLD: no fresh MAC -> send nothing this frame
if steer_command is not None:
    can_sends.append(steer_command)
```

Same pattern for `STEERING_LTA_2` (0x131) at `self.frame % 2`. The software counters
(`secoc_lka_message_counter` etc.) are left as-is but unused by the oracle (the resident
owns freshness); keep the RESET_CNT handling so the rest of the state machine is intact.

`build_sync_mac` (line 100) is only used to *verify* the incoming sync; leave it. Our
`tss3_signer.sign_sync()` can produce a sync MAC if we ever need to *send* one.

## Real-time analysis (the open risk — measure, don't assume)

- Toyota LKA is 42–100Hz, LTA-2 ~50Hz. Control loop is 100Hz (10ms) and must not block.
- One oracle round-trip = 4 CAN frames out + response wait: best ~8ms, 80ms timeout, on
  a shared 500k bus already ~900k rx. That is NOT a drop-in 100Hz signer.
- `AsyncOracleMac` keeps the loop unblocked, but a frame it returns may be several ms
  old → an older freshness counter. The EPS may reject out-of-window MACs. **Whether the
  window tolerates our latency is unknown until measured** — the acceptance test prints
  oracle p90 latency vs the 42Hz budget and does the valid/tampered DTC comparison.

### Decision gate after the lot test
- **Acceptance PASS + p90 latency comfortably under budget + no lag rejection** → proceed
  to a *small-bounded-torque* actuation test (next step, still at the lot).
- **Acceptance PASS but latency/lag marginal** → the resident is proven as a signer but
  not viable for live closed-loop at rate. Options: a leaner oracle round-trip (fewer
  carrier frames, tighter timeout), rate-reduced LTA angle-hold only, or pursue the
  SecOC key for software-speed `add_mac` (host-tracked counter, identical to mainline) —
  which is the clean long-term answer.
- **Acceptance FAIL** → stop. The resident MAC is not what the EPS expects on the receive
  path; re-examine the resident freshness source before anything else. No torque.

## What this patch does NOT change
Torque/angle magnitude and all steering limits stay in the carcontroller + safety. This
patch only attaches a MAC to a command the carcontroller already built and rate-limited.
