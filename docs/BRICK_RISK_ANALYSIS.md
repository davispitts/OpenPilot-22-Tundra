# Tundra EPS flash patch — brick-risk analysis
2026-11-30. Spare rack 89650-34050 (8965F3401200 / 8965F3402200). Bench only.

## Reframe: what "brick" actually means here
We enter via the BOOTLOADER (startup-programming-race), which lives at 0x0-0x18000 and
is NEVER erased by the patch. The HSM is untouched. So a failed APP flash is almost always
RE-FLASHABLE: re-run the race -> re-enter BL -> re-write the correct block. Truly
unrecoverable outcomes are narrow:
  (a) corrupting the bootloader region  -> we never write below 0x18000. Avoided by design.
  (b) power loss mid-erase/program leaving a block physically indeterminate -> stable bench
      power only; a half-erased block is re-erasable if BL entry still works.
  (c) losing BL entry (race stops working) -> race has been reliable on a fresh/rested rack.
Keep a verified restore path + never touch <0x18000 and the dominant failure is
"app won't boot until re-flashed," not "dead silicon."

## What is already de-risked (proven offline, no hardware)
- BL_KEY ba052435f8843f985fd1329d2b6117b0 verified (payload.bin + full CUW, all CMAC OK).
- Integrity-CRC model CONFIRMED on BOTH stock images: CRC32(poly 0xEDB88320, init/final
  0xFFFFFFFF) over 0x18000..0xFFDF0 == 0xFFFFFFFF with stock adjust words
  CPU1 401e8de1 / CPU2 8330c925.
- Patched end-state PROVEN offline (residue 0xFFFFFFFF):
    CPU1 8965F3401200: egg block 0x30000, adjust word @0xFFDEC = c0 28 28 c2
    CPU2 8965F3402200: egg block 0x28000, adjust word @0xFFDEC = 68 2e 68 58
  => We do NOT need the ECU to compute the CRC adjust. Hardcode + verify these.

## Patch mechanism (per CPU): two 0x8000 block erase+reprogram
  1. egg block (CPU1 0x30000 / CPU2 0x28000): 4 bytes at egg -> 01 52 7f 00
  2. crc block 0xF8000: adjust word @0xFFDEC -> (above)

## Brick vectors, ranked (egg-hunter main.c / flash_patcher.py vs chouch0u)
R1 HIGH  Data-ready poll bug. main.c: `while (FACI_FASTAT & (1<<21))` polls a RESERVED
         always-0 bit -> never paces the 128 halfword writes -> program-data-buffer overrun
         -> PRGERR / corrupted program data. chouch0u polls FSTATR bit 11 (0x800) per its
         explicit "the prior bit 21 is reserved; the old poll never paced writes" comment.
         FIX: poll bit 11.
R2 HIGH  No error-bit checks. main.c faci_wait_ready only tests FRDY (bit15); never the
         FSTATR error mask 0x7040 (FLWEERR|DBFULL|PRGERR|ERSERR|ILGLERR) or FASTAT 0x10.
         A failed erase/program is reported as success -> silent corruption, proceeds to
         next block. chouch0u checks after every op. FIX: add status_error() gate.
R3 HIGH  One-shot, no readback, no recovery. flash_patcher does egg-block + crc-block in a
         SINGLE shellcode run per CPU, trusting the shellcode's own 0x600D verdict. If it
         dies between the two block writes, integrity is broken (patched insn, stale adjust)
         -> app refuses to boot. No byte-exact host readback. chouch0u: stage each write,
         power-cycle, stream the WHOLE sector back to host, verify byte-exact, restore path.
R4 MED   No pre-erase exact-idle check. Starting P/E from a dirty FACI state (previous
         aborted op) can misbehave. chouch0u requires FPMON==0x80, FSTATR==0x8000, rest 0.
R5 MED   On-ECU CRC-adjust computation. main.c computes the adjust word live; a range/endian
         slip writes a wrong word -> integrity fails. ELIMINATED: use offline-proven words.
R6 MED   Watchdog stubs at 0xFEBF1188/11AC/11D2 are "unverified boot-RAM helpers" (ghidra
         dumper refused to call them). Feeding a bad pointer mid-erase -> crash -> brick.
         Both main.c and chouch0u use them guarded by value!=0 && !=0xFFFFFFFF.
         FIX: READ-ONLY preflight to confirm sane pointers on OUR rack before any erase.
R7 MED   Power loss during P/E. Stable 13.5V bench supply; no toggling once in the bootloader.
R8 MED   Dual-CPU asymmetry. If CPU1 patches and CPU2 fails -> mismatched pair, unknown
         SecOC behavior. Keep stock images + restore path for BOTH; be ready to finish or
         revert both.
R9 LOW   Wrong target. egg-hunter requires exactly 1 egg match (aborts on 0/>1). Confirmed
         exactly 1 per CPU in our decrypted images.

## Recommended safe build (port chouch0u's SAFETY onto our target)
- Use chouch0u faci_dual.h driver (bit-11 poll, 0x7040 error gate, exact-idle precondition)
  NOT the egg-hunter's main.c driver.
- Keep our egg offsets + patch bytes + OFFLINE-proven adjust words (hardcoded, refuse others).
- Stage with host readback after EACH block: write egg-block -> stream block to host ->
  verify byte-exact vs offline image -> then crc-block -> readback -> verify. Per CPU.
- READ-ONLY preflight first: dump egg block, crc block, stub pointers (0xFEBF1188/11AC/11D2),
  MAGIC regions; confirm they match offline images + sane stubs. No erase yet.
- NON-DESTRUCTIVE round-trip dry run: erase+reprogram ONE block with UNCHANGED stock data,
  readback-verify identical. Proves erase/program/recover works before any real change.
- Build a per-block restore payload (reprogram stock block) = instant revert to stock.
- Order per CPU: egg-block then crc-block; verify readbacks each step; only advance to CPU2
  after CPU1 reboots and responds.
- Reuse our proven one-shot race transport; add the readback receive loop. Build
  flash_payload.bin (compile egg-hunter for RH850, package with BL_KEY) via the v850 docker.

## Still needs the live rack to fully de-risk
- FACI P/E real-silicon behavior + watchdog-stub validity -> the read-only preflight and the
  stock-block round-trip dry run cover these before any destructive write.
