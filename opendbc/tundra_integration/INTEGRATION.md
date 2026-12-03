# Tundra TSS2.5 oracle control integration (wire-up)

The full set of edits that turn "recognized, passive" into "openpilot steers the Tundra via
the resident signer, with a clean disengage if the signer lags." Modeled on the proven
`spanconstant5/openpilot` TSS3 integration, adapted to TSS2.5 (0x2E4 `STEERING_LKA` + 0x131
`STEERING_LTA_2`, `add_mac` wire format; resident oracle on 0x777→0x7A9).

## ⛔ Gate — do not apply until BOTH hold
1. `device/acceptance_test_zero_torque.py` passes (EPS accepts the resident MAC) **and**
   prints oracle p90 latency in the ~17–32ms band the 4-deep pipeline needs.
2. You are at the empty lot, daylight, parked, following `docs/STAGE2_LOT_PROCEDURE.md`.

This integration makes openpilot *able* to command steering. Every edit below is reversible
(installer backs up each file). Torque authority and limits stay in the carcontroller +
panda safety; this only attaches a MAC and wires the failsafe.

## Pieces
- `opendbc/tundra_oracle_signer.py` — `PipelinedOracleSigner` (engine; transport-free,
  loop-driven, publish-in-order, `available` with 90ms timeout). Already in the repo.
- `opendbc/tundra_integration/signer_response.dbc` — `SIGNER_RESPONSE` (0x7A9) message to
  append to `toyota_secoc_pt`.
- edits to `carstate.py`, `carcontroller.py`, `car_events.py`, `selfdrived/events.py`, and
  `cereal/car.capnp` (below).
- `device/install_tundra_integration.py` — copies the module, appends the DBC message, backs
  up the four code files, and import-validates (prints the manual code edits it can't safely
  auto-apply to safety files).

---

## 1. cereal — new CarState field + Event (car.capnp)
Stock v0.11.2 cereal has neither; add both (pick free field numbers in your capnp):
```
# struct CarState:
  signerUnavailable @<N> :Bool;
# enum EventName:
  signerUnavailable @<M>;
```
Rebuild cereal (`scons cereal/` or the tree build) after editing.

## 2. DBC — append SIGNER_RESPONSE (0x7A9)
Append `signer_response.dbc` to `opendbc/dbc/toyota_secoc_pt.dbc` (or the generator input),
regenerate. 0x7A9 is quiet unless we request, so it's event-rate (freq 0) in the parser.

## 3. carstate.py (toyota)
`__init__`, inside `if CP.flags & ToyotaFlags.SECOC.value:`
```python
self.signer_responses = []
self.signer_available = False     # written back by the carcontroller each frame
```
Add `("SIGNER_RESPONSE", 0)` to the **pt** CANParser message list (the bus the EPS/0x7A9 is
on — bus 0).
In `update()` (or the secoc branch), after `cp = can_parsers[Bus.pt]`:
```python
if self.CP.flags & ToyotaFlags.SECOC.value:
  raw = cp.vl_all["SIGNER_RESPONSE"]
  resp = []
  for i in range(len(raw["SIGNER_SEQUENCE"])):
    if int(raw["SERVICE_ID"][i]) != 0xC9:
      continue
    seq = int(raw["SIGNER_SEQUENCE"][i])
    if int(raw["SIGNER_SEQUENCE_INVERTED"][i]) != (seq ^ 0xFF):
      continue
    tv = int(raw["TRAILER"][i])                 # 32-bit LE: fv4<<28 | mac28
    resp.append({"seq": seq, "status": int(raw["STATUS"][i]),
                 "mac28": tv & 0x0FFFFFFF, "fv4": (tv >> 28) & 0xF})
  self.signer_responses = resp
  ret.signerUnavailable = not self.signer_available
```

## 4. carcontroller.py (toyota)
Top:
```python
from opendbc.car.toyota.tundra_oracle_signer import PipelinedOracleSigner
from opendbc.car.toyota.tss3_signer import STEERING_LKA, STEERING_LTA_2
```
`__init__`:
```python
self.is_tundra = self.CP.carFingerprint == "TOYOTA_TUNDRA"
# one pipeline per DataID (separate EPS receive-counters for 0x2E4 vs 0x131)
self.lka_signer = PipelinedOracleSigner() if self.is_tundra else None
self.lta_signer = PipelinedOracleSigner() if self.is_tundra else None
```
Replace the LKA `add_mac` call (mainline ~line 137). `now_ns` is `now_nanos`:
```python
steer_command = toyotacan.create_steer_command(self.packer, apply_torque, apply_steer_req)
if self.CP.flags & ToyotaFlags.SECOC.value:
  if self.is_tundra:
    self.lka_signer.collect_decoded(CS.signer_responses, now_nanos)
    signed, reqs = self.lka_signer.step(STEERING_LKA, steer_command[1][:4], now_nanos)
    for addr, fr in reqs:
      can_sends.append((addr, fr, steer_command[2]))          # 0x777 request carrier frames
    if signed is not None:
      can_sends.append((steer_command[0], signed, steer_command[2]))
    # signed is None -> send nothing; panda re-forwards stock camera after ~100ms
    CS.signer_available = self.lka_signer.available
  else:
    steer_command = add_mac(self.secoc_key, int(CS.secoc_synchronization['TRIP_CNT']),
                            int(CS.secoc_synchronization['RESET_CNT']),
                            self.secoc_lka_message_counter, steer_command)
    self.secoc_lka_message_counter += 1
    can_sends.append(steer_command)
else:
  can_sends.append(steer_command)
```
Do the same for `STEERING_LTA_2` (mainline ~line 160, inside `self.frame % 2 == 0`) using
`self.lta_signer` and `lta_steer_2[1][:4]`. Keep `create_lta_steer_command_2(self.packer,
self.frame // 2)` as the unsigned builder.

> Availability note: `CS.signer_available` is set by the carcontroller and read by carstate
> next cycle into `ret.signerUnavailable` — the same one-frame handoff span uses. If either
> pipeline goes unavailable, disengage (below) fires.

## 5. car_events.py
In the Toyota `_create_events` (or equivalent), after the existing adds:
```python
if CS.signerUnavailable:
  events.add(EventName.signerUnavailable)
```

## 6. selfdrived/events.py
```python
EventName.signerUnavailable: {
  ET.IMMEDIATE_DISABLE: ImmediateDisableAlert("Signer Unavailable"),
  ET.NO_ENTRY: NoEntryAlert("Signer Unavailable"),
  ET.PERMANENT: NormalPermanentAlert("openpilot Unavailable", "Signer Unavailable"),
},
```

## 7. panda safety
Recognition already set the panda to the **toyota** safety model, which enforces
`STEERING_LKA`/`LTA` torque + rate limits and the SecOC flag. Two behaviors we rely on,
to verify on-device (static) before torque:
- **Fallback to stock:** when openpilot stops sending 0x2E4/0x131, the panda must let the
  stock camera's frames through (so the car keeps a valid command). Standard comma Toyota
  behavior; confirm it holds on this harness (camera plugged) by going silent and watching
  the EPS stay happy.
- **Torque/rate caps** are the real backstop. Keep mainline Toyota limits; the first
  actuation test uses a *lower* cap on top (carcontroller-side), never higher.

## Validation gate after applying
1. Build/import clean (installer checks `from opendbc.car.toyota.carcontroller import ...`).
2. Static, parked, camera plugged: engage is still blocked until signer available; confirm
   that pulling the signer (kill requests) raises `signerUnavailable` → immediate disable
   within ~90ms and the dash does NOT fault (panda fell back to stock).
3. Only then: `docs/STAGE2_LOT_PROCEDURE.md` Step 4 (small bounded torque).
