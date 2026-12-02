# OpenPilot on the 2022+ Toyota Tundra (SecOC EPS)

Reverse-engineering and openpilot port work to enable **lateral (steering) control**
on the 2022+ Toyota Tundra, whose EPS (electric power steering ECU) enforces **Toyota
SecOC** message authentication. The SecOC key is resident in the EPS HSM and is **not
extractable**, so this project takes a **key-less, on-ECU signing** approach instead of
trying to recover the key.

> ⚠️ Read [SECURITY.md](SECURITY.md) before doing anything with this. This operates on a
> safety-critical steering ECU. All work to date is on a **spare bench EPS**, motor
> unpowered. Nothing here has been validated on a moving vehicle.

## The approach

Toyota SecOC (TSS2.5 family — RAV4 Prime / Sienna / Tundra) authenticates the stock
steering messages:

| Msg | CAN ID | Purpose |
|-----|--------|---------|
| `STEERING_LKA`   | `0x2E4` | torque command |
| `STEERING_LTA_2` | `0x131` | angle command |
| `SECOC_SYNCHRONIZATION` | `0x00F` | trip/reset freshness broadcast |

For each authenticated message the MAC input is
`[CAN_ID (16b)][first 4 payload bytes (32b)][full freshness (48b)]`, AES-CMAC truncated
to 28 bits; the on-wire trailer is `[msg_cnt_flag<<2 | reset_flag (4b)][MAC (28b)]`
(identical to mainline opendbc `add_mac`).

Because the key is in the HSM, openpilot can't compute the MAC. Instead a small
**RAM-resident request-signer** is installed into the EPS over UDS; it signs on demand
using the EPS's own stock SecOC encoder (its own freshness state), and answers over a
`0x777 → 0x7A9` request/response oracle. openpilot hands it `[CAN_ID][payload]`, gets back
the MAC + freshness nibble, and assembles the finished frame. The resident is **RAM-only**
and reverts on every power cycle (deliberate: brick-avoidance).

## Status (bench, spare EPS `8965F3401200`)

- ✅ Resident installs via the boot-race / app-programming path, RAM-only.
- ✅ Resident signs TSS2.5 messages: DataID, payload, and freshness each correctly fold
  into the MAC (verified by differential on the bench, 4/4).
- ✅ opendbc frame assembly is **byte-identical** to mainline `add_mac` (self-test).
- ✅ Resident retargeted to also produce the `0x00F` **sync-MAC** (`build_sync_mac` form).
- ⏳ **Open:** the bare bench EPS stays dormant without an active SecOC trip; waking it
  (forged `0x00F`) + end-to-end acceptance + actuation is the current work. See
  [docs/RESIDENT_PORT_STATUS.md](docs/RESIDENT_PORT_STATUS.md).

## Layout

```
opendbc/        openpilot-side port: the signer transport + port notes + bench test
  tss3_signer.py                 SignerTransport, tss_application, assemble_secoc_frame,
                                 sign_message, build_sync_application, sign_sync
  TUNDRA_TSS3_PORT_NOTES.md      the TSS2.5 model + integration notes
  tools/tss3_signer_bench_test.py
bench/          bench tooling (python-can over can0)
  install_signer.py              boot-race install of the RAM-resident signer + probe
  actuate_sync.py                forge 0x00F + inject signed 0x2E4, watch for actuation
  secoc_acceptance_probe.py      valid vs tampered-MAC differential
  dtc_probe.py                   read-only SecOC DTC differential
resident/       how the RAM-resident signer is built (on kai's framework)
docs/           design notes, bench logs, brick-risk analysis
```

## Building the resident

The resident is built on **[kaikozlov/ghidra_rh850](https://github.com/kaikozlov/ghidra_rh850)**
(kai's RH850 tooling / signer framework — not vendored here). This repo carries only the
**Tundra-specific changes** on top of it; see [resident/README.md](resident/README.md).

## Credits

- SecOC model and `add_mac` / `build_sync_mac` reference: **[commaai/opendbc](https://github.com/commaai/opendbc)**.
- RH850 resident-signer framework and resolver: **[kaikozlov/ghidra_rh850](https://github.com/kaikozlov/ghidra_rh850)** (kai).
- Tundra port + bench work: Davis.
