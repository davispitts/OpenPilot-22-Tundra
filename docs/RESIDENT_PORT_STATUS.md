# Tundra request-signer RAM-resident — port status (read-only RE)
2026-11-30. Firmware: decrypted T-0035-22 / 8965F3401200 (CPU1). No hardware touched.

## Headline
kai's TSS3 request-signer resident is GENUINELY PORTABLE to the Tundra (TSS2.5).
The scheduler architecture matches and all signer primitives are present. The port is
re-deriving a handful of TSS3-specific resolver constants for TSS2.5 — each one
disassembly-VERIFIED, not blind-swapped (this runs the steering loop).

## Evidence the architecture matches
- Startup/foreground coordinator found at 0x05D33A: exact TSS3 tail shape
  `0032 <jarl22> e0876001 <jarl22> 40063f00`, 21-call startup span.
- Foreground loop at 0x05FC4E is STRUCTURALLY IDENTICAL to TSS3: all 10 call sites are
  jarl22 at the same offsets (+0x1E,+0x26,+0x2A,+0x2E,+0x32,+0x36,+0x3A,+0x3E,+0x42,+0x4C).
  fg calls: 0x05EA5A,0x05EF96,0x06B4E8,0x060FDE,0x06B508,0x0608C0,0x06B4E8,0x060CE2,0x06B508,0x05EC5E
  (0x06B4E8/0x06B508 repeat = paired timing begin/end; 0x0608C0 = aggregate).
- All signer building blocks present in CPU1 (earlier scan): stock freshness encoder 0x8878C,
  CAN-write 0x7C042, command5-sync 0x82402, slot4-config 0x2568C, RX producer 0x761E4/0x78E50,
  startup shadow-copy 0x5D220, MPU table 0x2D020. Request/response CAN 0x777/0x7A9 present.
- CPU2 (8965F3402200): signer primitives present but NO CAN-write and ZERO 0x777/0x7A9 refs
  -> CPU2 is off the openpilot request path; best-case for a CPU1-only resident.

## probe_request_signer_contract (9 components) on Tundra
  geometry   RESOLVED (build 1MiB image, app@0x18000, 0xFF fill)
  mpu        RESOLVED (mpu_table=0x2D020)
  execution  PARTIAL  (coordinator+foreground MATCH after supplying Tundra foreground SHA;
                       then fails at idle_fast TAUJ0 table)
  identity   RE-DERIVE (TSS3 assumes an 8965H app ID; Tundra app ID = 8965F3401200,
                       secondary = 8A3113402000, no 8965H)
  boot       RE-DERIVE (recover_boot_handoff finds 0 TSS3-shaped candidates)
  request    BLOCKED on execution
  signer_abi BLOCKED on execution   <- the part that actually makes valid MACs; not yet reached
  memory     BLOCKED on signer_abi
  receive    BLOCKED on execution,request

## Constants to re-derive for TSS2.5 (each VERIFY in Ghidra, do not blind-swap)
1. identity ID scheme: Tundra uses 8965F3401200 as app ID (+ 8A3113402000 secondary); build
   f181 accordingly. DERIVED (values known) — just needs the resolver branch.
2. foreground-shape SHA: Tundra normalized 92-byte loop =
   dd76629ee6b9ad4aa20ac1e56ad9785054110d5bccf9260bd018e49f823c6628
   DERIVED. VERIFY the non-call bytes are the same instructions (only immediates differ) by
   disassembling 0x05FC4E vs the TSS3 loop before trusting it.
3. idle_fast TAUJ0 interval table: TSS3 constants (16000,32000,80000,400000) absent on Tundra;
   find the Tundra timer table + channel/counter + idle-minimum by disasm. NOT yet derived.
4. boot-handoff shape: re-derive the Tundra boot handoff candidate. NOT yet derived.
5. signer_abi / request / receive: not yet reached (blocked behind execution/idle_fast).
   Expect further TSS3 constants here; the primitives exist so odds are good, but each needs
   verification.

## Why NOT just force the constants
The resolver's exact-shape gates exist to stop a resident being built on a mis-identified
scheduler. Blind-swapping to force "resolved" would defeat that safety on a steering ECU.
Each Tundra constant must be confirmed semantically (disasm) before the resident is built.

## Recommended next step
Do the verified re-derivation in Ghidra on the Mac (ghidra_rh850 module) for items 2-5:
load 8965F3401200 at base 0x18000, confirm the foreground loop + idle timer + boot handoff +
signer ABI, then encode a Tundra profile/branch in the resolver. THEN build (Docker v850 image)
and bench-test the resident before any driving. RAM-only = recoverable, but a resident that
runs the steering schedule must be bench-validated first.

## Delivery (already proven)
tundra_full_exploit.py: startup race -> SecurityAccess unlock (f05f36b7..) -> authed 4KB RAM
payload (BL_KEY ba052435..). The resident is just a different packaged payload on this pipe.

## Update — sandbox structural search exhausted for remaining constants
- idle_fast TAUJ0 table: TSS3 interval values 80000 & 400000 appear 0 times in the Tundra
  image. TSS2.5 uses a different tick/timer scheme -> must be re-derived by DISASSEMBLY
  (find the Tundra OS-tick timer, counter reg, idle-remaining threshold). Not byte-searchable.
- boot handoff: likewise needs disasm.
- Therefore further port progress needs Ghidra (ghidra_rh850 module) on the Mac. Ghidra is
  NOT installed yet (Java present). That is the next setup step for the port; Docker/v850 is
  only needed later, at resident BUILD time.
Confirmed-here vs needs-Ghidra:
  CONFIRMED here: geometry, mpu, coordinator 0x05D33A, foreground loop 0x05FC4E (10 jarl22
    sites identical), foreground SHA dd76629e.., identity values, all signer primitives present.
  NEEDS GHIDRA: idle timer, boot handoff, signer_abi/request/receive verification, and
    instruction-level confirm of the foreground loop before building.

## Update 2 — foreground loop CONFIRMED equivalent (no Ghidra needed)
Diffed the Tundra foreground loop (0x05FC4E) against the camry TSS3 loop (0x66062),
both normalized (10 call sites + 2 disp fields zeroed). They differ in exactly 2 bytes,
both the SAME field: the 16-bit displacement of the tick-flag access.
  camry  tick flag = 0xFFFFB111  (resident TICK_FLAG_ADDRESS, disp -0x4EEF)
  tundra tick flag = 0xFFFFB15B  (disp -0x4EA5)   <-- recovered Tundra constant
All opcodes + all 10 jarl22 call-sites identical => same instruction sequence, operand-only
difference. => Reusing the foreground shape (hash dd76629e..) is SAFE. Resident's
TICK_FLAG_ADDRESS/TICK_FLAG_R0_DISPLACEMENT must be set to 0xFFFFB15B / -0x4EA5 for the Tundra.
Question 4 (foreground confirm) ANSWERED without a disassembler.

## Toolchain reality (why I can't run the Ghidra step for you)
The device bridge is a Linux VM with your Mac folders mounted, NOT your macOS shell:
java 11 (Ghidra 12.x needs JDK 21), no brew/cargo/ghidra, and each bridge command is
capped at 180s while Ghidra analysis runs minutes. So the Ghidra build+analysis must run
on macOS (your side). I DID: generate CodeFlash.bin, register tundra-8965F3401200 (resolves
via tools/gtarget), and answer question 4 above by diffing against the mounted camry image.
Remaining for the Ghidra survey (idle timer, boot handoff, signer-ABI confirm, CPU2 xrefs):
run TundraRESurvey.py per TUNDRA_GHIDRA_SETUP.md, send me ~/tundra_re_out/.

## Update 3 — RH850 disassembler built on the VM; foreground+gate confirmed by disasm
Built v850-elf binutils 2.41 in the Parallels VM -> /opt/v850/bin/v850-elf-objdump
(disassembles with `-m v850:rh850`). Reusable helper: eps-toolkit/disas.sh START STOP.
This is the capability that was missing; no Ghidra/JDK21 needed for the targeted work.

Confirmed by real disassembly (not inference):
- Foreground loop 0x5FC4E: `tst1 4,-20133[r0]` / `clr1 4,-20133[r0]` => TICK FLAG = 0xFFFFB15B
  bit 4 (resident TICK_FLAG_ADDRESS=0xFFFFB15B, disp -0x4EA5). tick_counter = gp-0x746D
  (pattern 24f6.. 6008410a800b present => recover_tick_counter resolves automatically).
  The 10 fg calls: 0x5EA5A,0x5EF96,0x6B4E8,0x60FDE,0x6B508,0x608C0,0x6B4E8,0x60CE2,0x6B508,0x5EC5E.
- SecOC gate 0x30C22: a 5-byte compare routine (cmp r8=5 bytes [r6] vs [r7]; return r10=1 match
  / 0 mismatch). Caller 0x30C5A loads len 5, calls it, sets accept (r29=0x5A) on match.
  Flash egg-patch 88000152->01527f00 = `mov 1,r10; jmp[lp]` (always-accept) — NOT our path;
  the resident makes this compare pass with a genuine MAC instead.
Saved: disasm_foreground.txt, disasm_secoc_gate.txt in eps-toolkit.

Remaining (now doable via objdump on the VM, iteratively): locate+disasm the stock TAUJ0
timer-init (adapt resolve_idle_fast) and the boot-handoff function (adapt recover_boot_handoff);
then the repo resolver auto-resolves signer_abi/request/receive for the Tundra profile.

## Update 4 — resolver port ledger (same code, per-target offsets)
Method: adapt each TSS3 resolver stage to the Tundra by re-deriving its offset/constant
against the camry reference + objdump. Every divergence so far is operand-level.

RESOLVED / DERIVED for the Tundra:
  identity           app 8965F3401200, secondary 8A3113402000 (no 8965H)
  geometry, mpu      ok (mpu_table 0x2D020)
  execution          coordinator 0x5D33A, startup_first 0x5D342, startup_after 0x5D392,
                     startup_final 0x6A35A, startup_count 0x14, foreground 0x5FC4E,
                     foreground SHA dd76629e.., timing_flag 0x2D2F4, gp 0xFEBEB800, tp 0x23D98
  tick flag          0xFFFFB15B bit4 (disp -0x4EA5); tick_counter gp-0x746D (auto-resolves)
  request            ring_words 0x228, ring_base 0xFEBE486C, ring_producer 0xFEBE512E,
                     0x777 rule @0x23014 [0x777,0x360000,0x400,0] — size is 0x400 (TSS3=0x2000)
  freshness_encode   0x8878C; freshness_init 0x8873C (fe-0x50; TSS3 uses fe-0x64), prefix 800721002436 ok
  idle_fast          same P1M-E TAUJ0 ch3 @0xFFE5001C (resident hardcodes counter+threshold); stub ok
  boot_handoff       N/A — lives in bootloader 0x0-0x18000 which our CUW image lacks; resident
                     runs in app foreground and does not call it. Treat as not-required for Tundra.

REMAINING per-target offsets to re-derive (objdump vs camry ref):
  signer_abi: auth_trip/auth_reset disps (TSS3 at fe-0x5E; Tundra layout shifted ~0x14),
              command5_done disp, slot4/command5 (signatures present, offsets TBD)
  response_handle: "application transmit-resource table" pattern differs on Tundra
  memory: state_base / scratch_base (via command5_globals)
  receive: receive-path shape
Each is operand-level; the primitives all exist in CPU1. No blockers found — just RE legwork.
Tooling: /opt/v850/bin/v850-elf-objdump + eps-toolkit/disas.sh on the VM.

## Update 5 — Ghidra 12.1.4 + RH850 module operational on the VM
Installed Ghidra 12.1.4 PUBLIC + JDK 21 on the Parallels VM; compiled the vendored
ghidra_v850 SLEIGH module (v850e3:LE:32:default). CodeFlash.bin imported/analyzed/saved
(project /home/parallels/gproj2). Java survey (TundraSurvey.java) extracts xrefs+disasm of
any function -> eps-toolkit/tundra_re_out/. (ARM64 decompiler native: build step TBD; not
needed for xrefs/disasm.)
Findings:
- gate 0x30C22 = shared 5-byte memcmp with 11 callers (0x30C60 is the len-5 SecOC-MAC caller).
  => a flash egg-patch (always-match) would corrupt all 11 sites. Reinforces resident path.
- coordinator 0x5D33A confirmed: 21 startup jarls -> startup_final 0x6A35A -> ei -> fg 0x5FC4E.
- freshness encoder 0x8878C (2 callers 0x88862/0x88CD4): packs freshness->6-byte wire form.
- can-write 0x7C042 (caller 0x78612): online-state check -0x57A8 present (matches resolver).
- cmd5 0x82402: state block gp+0x5B98..0x5BB5.
Next: pin signer-state offsets (auth_trip/reset, command5_globals=gp+0x5B98) + response_handle
CanIf tables via Ghidra xrefs, then assemble the Tundra SignerConfig.

## Update 6 — COMPLETE Tundra contract resolved
probe_request_signer_contract() => COMPATIBLE. All stages resolved (identity, execution,
request, receive, signer_abi, memory, mpu, runtime_config); boot = N/A (bootloader absent,
resident runs in app foreground). 7 operand-level resolver patches; full contract in
tundra_contract.json, clean config in TUNDRA_SIGNER_CONFIG_FINAL.md, patched resolver in
tundra_resolver_patched.py. 4 items flagged for kai to confirm (auth_trip/reset, memory
layout variant, secondary-ID/F181, idle tick period). This is the complete config to send kai.
