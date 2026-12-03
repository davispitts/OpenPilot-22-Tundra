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

## Real-time: pipeline it, don't block (reference: spanconstant5/openpilot TSS3)

Corrected understanding after studying the proven TSS3 oracle integration in
`spanconstant5/openpilot` (`opendbc/car/toyota/tss3.py`). That fork runs a **key-less
on-ECU signer in production** for TSS3 Corolla/Camry/Crown. The Tundra is TSS2.5 (a
different message: 0x2E4/0x131 vs their CONTROL_REQUEST), but the signing *architecture*
transfers directly, and it settles the "is the oracle fast enough" question:

- Their signer answers in **17ms p50 / 32ms p99**. Ours is the same shape of round-trip.
- They do **not** block and they do **not** need the key. They keep **`SIGNER_MAX_PENDING
  = 4` requests in flight** (a pipeline): each control frame, publish the oldest *ready*
  signed frame and submit the newest command to sign. The 17–32ms latency is hidden by
  the pipeline depth; one signed frame is published per control frame.
- Control rate is `DT_CTRL` (their comment math assumes ~100Hz; the Tundra steering
  cadence is lower — LKA ~42Hz, LTA-2 ~50Hz — which only *widens* the margin). So the
  oracle is fast enough for live steering when pipelined. **Scratch "need the key for
  rate"** — the key would make signing trivial but is not required for throughput.

So replace `AsyncOracleMac` (thread + latest-frame) with a **pipelined in-loop signer**
modeled on `tss3.py.SignerTransport`: an ordered `pending` dict keyed by signer sequence,
publish-in-order (drop lost/stale), one publish + one new sign per frame. Our resident
owns the freshness counter and answers in order, so publishing in sign-order keeps the
EPS receive-counter monotonic — the same invariant span relies on.

## Failsafe / disengage on signer lag (the layered model to copy)

span enforces a three-layer failsafe; we mirror it for TSS2.5:

1. **openpilot disengages (≈90ms).** `SIGNER_TIMEOUT_NS = 90ms`. If no valid signed
   response arrives within ~90ms of the last publish/probe (or a request is rejected, or
   CAN goes invalid), `signer.available = False`. carstate sets `ret.signerUnavailable =
   not available`; car_events raises `EventName.signerUnavailable` →
   **`ET.IMMEDIATE_DISABLE`**. openpilot drops out instantly — no stale/unsigned steering.
2. **panda falls back to stock (≈100ms).** `CONTROL_REQUEST_TIMEOUT_NS = 100ms`: if
   openpilot's signed command stops for 100ms, the panda **re-forwards the stock camera's
   steering command**, and restarts the angle rate-limit from the measured angle after the
   gap (no jump). The car is never left unprotected — it degrades to **stock LKA**, exactly
   the "fail to manual, never to unsafe" rule. For TSS2.5 this is the standard comma panda
   behavior (camera's 0x2E4/0x131 passes through when openpilot goes silent).
3. **car ECU latches (~1s).** The brake-ECU VMC flags request-loss ~90ms after the last
   valid command and latches a cruise fault if it persists ~1s — the car's own backstop.

Net: a lagging/dead signer → openpilot off in ~90ms → stock steering restored in ~100ms.
This must be wired (carstate `signerUnavailable`, the `signerUnavailable` event, and the
`available` timeout in the signer) **before** any torque, and proven statically.

### Decision gate after the lot test
- **Acceptance PASS + p90 latency < ~32ms (pipeline hides it) + no lag rejection** →
  proceed to the pipelined signer + failsafe wiring, then *small-bounded-torque* actuation.
- **Acceptance PASS but latency erratic / counter rejection** → tighten the round-trip or
  reduce rate; the pipeline tolerates 17–32ms, not 80ms tails on a saturated bus.
- **Acceptance FAIL** → stop. The resident MAC is not what the EPS expects on the receive
  path; re-examine the resident freshness source before anything else. No torque.

## What this patch does NOT change
Torque/angle magnitude and all steering limits stay in the carcontroller + safety. This
patch only attaches a MAC to a command the carcontroller already built and rate-limited.
