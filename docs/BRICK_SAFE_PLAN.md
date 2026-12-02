# Tundra EPS — brick-safe plan & decision tree
2026-11-30. Spare rack 89650-34050 (dual-CPU 8965F3401200 + 8965F3402200). Bench only.

## Where we are
- Code execution on the rack: PROVEN (dump).
- BL_KEY ba052435f8843f985fd1329d2b6117b0: PROVEN (decrypts our CUW + the accepted RAM payload).
- CUW decrypted both CPUs; SecOC accept-gate ("egg") located: CPU1 0x30C22, CPU2 0x2F8E2.
- The gate is the SAME 58-byte routine in BOTH CPUs -> each CPU independently evaluates SecOC.
- Field report (Tim/@LS6Taco's contact): CPU1-only flash patch -> intermittent EPS lockups
  (cause unproven: borked CPU1 patch OR CPU2 redundancy tripping). CPU2 exploit never landed.

## The core risk, stated plainly
Two independent hazards:
  H1 BRICK: erasing/programming a steering ECU's Code Flash. Our part needs 2 blocks/CPU
     (egg block + CRC block 0xF8000) x2 CPUs = up to 4 flash ops, each a power-loss brick window.
     The egg-hunter main.c you have has NO backup/restore primitive -> highest brick risk.
  H2 HALF-WORKING: even a perfect CPU1 flash patch may fault via CPU2 (if CPU2 gates assist).
     This is Tim's exact symptom and is UNRESOLVED.

## Key insight: RAM-resident is both the safe SOLUTION and the safe DIAGNOSTIC
A RAM-resident neutralizes the gate at runtime and writes NOTHING to flash:
  - Essentially unbrickable: worst case a power cycle returns the EPS to bone-stock.
  - Leaves CPU1 flash pristine -> any flash-integrity form of CPU2 redundancy stays satisfied.
  - Reuses the delivery chain we already proved (race -> SA unlock -> authed RAM payload -> exec);
    the comma re-applies it each boot (kai's approach).
  - As a DIAGNOSTIC: running a CPU1 resident and watching whether assist works / whether CPU2
    faults answers H2 with ZERO brick risk and full recovery. This is the right first bench test.
Catch: if CPU2 independently gates assist, a CPU1-only resident still faults -> you then also
need a CPU2 resident, and CPU2 entry is the unproven part. (That's what RE question #3 decides.)

## Decision tree
1. STATIC RE (read-only, Ghidra on Mac) — see GHIDRA_RE_TASKSHEET.md.
   Resolve: does CPU2's gate gate assist? (a) no -> CPU1-only is enough; (b) yes -> need CPU2.
   Also confirm the egg patch is a clean always-accept (not a corrupt overwrite = Tim's lockup?).
2. If RE is ambiguous, confirm EMPIRICALLY & SAFELY with a CPU1 RAM-resident (no flash):
   observe assist + CPU2 fault behavior; power-cycle to revert. Needs the v850 toolchain
   (build chouch0u v850-cross-build Docker image on the Mac) to compile the resident for
   our egg blocks; our transport stack (tundra_full_exploit.py) delivers it.
3. CHOOSE:
   - Path A (preferred if viable): RAM-resident only. No flash, no brick path. If CPU2 needed,
     resident on both — contingent on CPU2 entry being solvable.
   - Path B (flash) ONLY if a resident can't meet the goal and RE says CPU1-only is clean:
     port chouch0u's SAFETY ARCHITECTURE to our part — probe backups, prove restore round-trip
     FIRST, ECU-local 32KB read-modify-write, kai's VALIDATE_ONLY dry-run, one op per power
     cycle, fail-closed indeterminate handling. Do NOT use the bare egg-hunter main.c.
     Prove restore on CPU1 before any patch; solve CPU2 recovery before touching CPU2.

## Hard rules before ANY destructive op (if we ever reach Path B)
- External RH850 programmer OR a known-good spare EPS physically on hand first.
- Stable bench power; never auto-retry; treat any post-trigger silence/timeout as INDETERMINATE.
- One CPU fully (patch+verify+confirm it still enters bootloader) before touching the other,
  so a bad CPU2 still leaves a recovery entry.
- Patch mechanics are consistent across chouch0u/kai/egg-hunter (CRC adjust @0xFFDEC,
  residue 0xFFFFFFFF, region 0x18000..0xFFDF0) — the math is not the risk; the physical
  erase/program and the dual-CPU arbitration are.

## Toolchain note
RH850 disassembly and payload compilation can't run in the cloud sandbox (no fetchable
v850 toolchain, Ghidra, or package source there). Both belong on the Mac:
  - Ghidra + ghidra_rh850 module (~/Desktop/ghidra_rh850-main) for the RE task sheet.
  - chouch0u v850-cross-build Dockerfile to build v850-elf-gcc for compiling payloads.
