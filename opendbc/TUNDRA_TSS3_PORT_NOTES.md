# Tundra 2022+ SecOC port — status

**EPS:** `8965F3401200` (CPU11) / `8965F3402200` (CPU12), cal variant `8A3113405000`.
Dual-CPU RH850 P1M-E. SecOC key is HSM-resident (not extractable) -> key-less
resident-signer model.

## SecOC model (corrected 2026-12-01)
The Tundra EPS is **TSS2.5 SecOC** (RAV4 Prime / Sienna family), *not* a bespoke
0x08A CONTROL_REQUEST consumer. It authenticates the **stock** steering messages:
- `STEERING_LKA` **0x2E4** — torque command
- `STEERING_LTA_2` **0x131** — angle command

For each, SecOC authenticates (mainline opendbc `add_mac`):
- data-to-auth = `[CAN_ID (16b)] [first 4 payload bytes (32b)] [full freshness (48b)]`
- on-wire frame = `[payload (32b)] [msg_cnt_flag<<2 | reset_flag (4b)] [truncated MAC (28b)]`

DataID == CAN ID. Confirmed from kai's Sienna SecOC RX analysis (six 0x50-byte
receive profiles) and matched byte-for-byte against mainline `add_mac`.

## Proven (bench, 2026-12-01, spare rack)
- RAM-resident request-signer installs via the boot-race / app-programming path
  (fresh-boot catch -> 10 02 -> app reappear -> SA secret f05f36b7... ->
  DID 0x203=01 00 00 00 00, RequestDownload `01 46 01 01`, trigger magic `45 01`).
  RAM-only, reverts on power cycle.
- Resident SIGNS: four classic 0x777 fragments (functional-nibble4 carrier) carry a
  28-byte application -> resident replies 0x7A9 magic 0xC9 with the 28-bit MAC +
  4-bit freshness nibble, signed by the EPS's own stock SecOC encoder (auth_trip
  0xFEBE5AB4 / auth_reset 0xFEBE5AB8, freshness_encode 0x8878C). 8/8 and 5/5 signed.
- Resident built from kai `ghidra_rh850` current source + Tundra resolver port
  (F181-callback / boot-handoff / 0x777-rule prologue variants) resolved from the
  `T-0035-22.cuw` Application.bin (secondary SW-ID `8A3113405000` patched at 0x17DC0).

## General TSS2.5 signer retarget (2026-12-01)
The resident is retargeted from the fixed 36-byte (DataID 0x8a00) CMAC input to a
**general SecOC signer**. Host places `[DataID_be16]` in `application[0..1]` and the
4 authenticated CAN payload bytes in `application[2..5]`; the resident appends its
own 6-byte full freshness at `application[6..11]` and CMACs the 12-byte input
`[CAN_ID][payload4][freshness6]`. Reuses the freed `scratch->freshness` area, so no
struct-layout or resolver change. Payload `tss3_8965F3401200_request_signer_payload.bin`
(tundra_signer_tss25_build, sha 0ba82ea6…) builds clean under the universal layout.

## opendbc integration
- `tss3_signer.SignerTransport` — proven oracle round-trip (CAN-interface-agnostic). DONE.
- `tss3_signer.tss_application(data_id, payload4, seq)` — builds the oracle application
  for 0x2E4 / 0x131. DONE.
- `tss3_signer.assemble_secoc_frame(payload4, resp)` and `SignerTransport.sign_message(
  data_id, payload, seq)` — assemble the completed 8-byte frame from the resident's
  mac28/fv4. **Byte-identical to mainline `add_mac` Step 4** (self-test: add_mac vs
  resident frame both `00000008dff4c242` for 0x2E4). No wire format is guessed. DONE.
- REMAINING — `CarController.update()` TSS2.5 path: emit stock `create_steer_command`
  (0x2E4) and `create_lta_steer_command_2` (0x131) + ACC, route each through
  `SignerTransport.sign_message()` and publish the signed frame. Use mainline's
  SecOC-car encoders unchanged; the only substitution is MAC source (resident, not key).

## Open validation (next bench / on-car, motor UNPOWERED first)
- EPS acceptance: inject a signed 0x2E4 and confirm `0x030` B20:B21 actual-angle tracks,
  **motor unpowered**, before any motor-powered steering.
- Round-trip latency at the 42 Hz LKA cadence (oracle request/response per frame).
- Per-DataID freshness correctness for 0x2E4 vs 0x131 (independent counters in the EPS).

## Deprecated / wrong models (do not revive)
- `secoc.add_mac_resident` (in-place zero-MAC placeholder on 0x2E4): WRONG — the resident
  is a 0x777->0x7A9 oracle, not an in-place bus rewriter.
- The 0x08A CONTROL_REQUEST application model: WRONG — kai confirmed the EPS does not
  consume 0x08A; it authenticates the stock TSS2.5 steering messages.
