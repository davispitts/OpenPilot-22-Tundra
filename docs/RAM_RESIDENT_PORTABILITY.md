# Tundra EPS — RAM-resident (kai request-signer) portability to TSS2.5
2026-11-30. Read-only signature scan of decrypted T-0035-22 firmware. No hardware.

## Why RAM-resident is the brick-safe goal
kai's TSS3 "request signer" resident (exploit/ram_runtime/request_signer/) does NOT disable
SecOC. With code-exec it calls the EPS's OWN stock freshness-encoder/MAC routine to put a
genuinely valid SecOC MAC on openpilot's steering requests. Consequences:
  - No flash erase/program -> essentially unbrickable (power cycle = bone-stock).
  - MAC is authentic -> accepted by any CPU that validates it (no CPU1/CPU2 conflict).
  - This is exactly the failure mode Tim hit with a flash patch (disabled CPU1, CPU2 rejected).
Only registered for TSS3 so far (Camry F33, Crown F30, Corolla HF). Tundra = TSS2.5, unported.

## Signature scan vs the TSS3 signer contract (resolver: tss3_request_signer_contract.py)
CPU1 8965F3401200 (real EPS control):
  FRESHNESS_ENCODER (stock SecOC signer)  FOUND 0x8878C   <-- critical, callable signer present
  LOWER_CAN_WRITE                         FOUND 0x7C042
  COMMAND5_SYNC                           FOUND 0x82402
  SLOT4_CONFIG                            FOUND 0x2568C
  RX_PRODUCER_PREFIX                      FOUND 0x761E4, 0x78E50
  STARTUP_SHADOW_COPY                     FOUND 0x5D220
  MPU_TABLE_PREFIX                        FOUND 0x2D020
  CAN request 0x777 / response 0x7A9      present (2 each)
  CLASSIC_RMBA_PAIR                       absent (TSS3 uses non-classic RMBA; expected)
  => Entire signer building-block surface present. Port = resolve these exact offsets into a
     Tundra profile; addresses differ from TSS3 so a new contract/profile is required.

CPU2 8965F3402200 (redundancy):
  FRESHNESS_ENCODER                       FOUND 0x80D6A  (has SecOC primitives)
  LOWER_CAN_WRITE                         ABSENT
  CAN 0x777 / 0x7A9                        ZERO references
  => CPU2 is NOT on the openpilot request/response CAN path and lacks the CAN-write primitive.
     Best-case signal that a CPU1-only resident suffices and CPU2 won't independently reject.

## Confidence
Signature presence = building blocks exist + address anchors. NOT proof of a working resident.
Still required (all read-only, no rack):
  1. Port kai's request-signer contract to the Tundra: resolve exact ABI offsets/ring/state/
     scratch bases for 8965F3401200 (anchors above), build a Tundra profile + runtime_config.
  2. Disassemble to confirm CPU2 has no independent RUNTIME torque cross-check that a valid
     MAC wouldn't satisfy (0x777/0x7A9 absence already makes this unlikely).
  3. Build the resident (needs v850-elf toolchain = chouch0u v850-cross-build Docker image;
     Docker NOT currently installed on the Mac). Deliver via our proven exploit stack
     (tundra_full_exploit.py: startup race -> SA unlock -> authed RAM payload).

## Recommendation
Pursue the RAM-resident request-signer port, NOT a flash patch. It is the only path with no
brick mechanism, and the firmware evidence says it is very likely portable to CPU1. Keep the
flash patcher (chouch0u safety architecture) as a fallback only, never the bare egg-hunter.
