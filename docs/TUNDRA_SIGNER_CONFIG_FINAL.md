# Tundra 8965F3401200 — COMPLETE request-signer contract (for kai)
Derived by adapting kai's TSS3 resolver (tss3_request_signer_contract.py) to TSS2.5,
verified against the camry-8965F3307000 reference + Ghidra 12.1.4 (v850e3) analysis.
probe_request_signer_contract() => COMPATIBLE (all stages; boot = N/A, see below).
Full machine-readable contract: tundra_contract.json. Patched resolver: tundra_resolver_patched.py.
Image: CodeFlash.bin (1MiB, app 0x18000..0xFFDF0), sha 86649f0b92f4ec968a6eadd3269be7c0ae8eb97ecbf60f4801c2e6056c17d478.
gp=0xFEBEB800  tp=0x00023D98

## RESOLVED contract
identity   app 8965F3401200 @0x20860; secondary 8A3113402000; f181
           023839363546333430313230300000000038413331313334303230303000000000
execution  coordinator 0x5D33A; startup_first 0x5D342; startup_after 0x5D392;
           startup_final 0x6A35A; foreground 0x5FC4E; timing_flag 0x2D2F4;
           tick_counter 0xFEBE4393; tick_flag 0xFFFFB15B bit4
runtime_config fg calls: timing_begin 0x5EA5A, pre_0 0x5EF96, pre_1 0x6B4E8, pre_2 0x60FDE,
           pre_3 0x6B508, aggregate 0x608C0, post_0 0x6B4E8, post_1 0x60CE2, post_2 0x6B508,
           (+ 0x5EC5E); app_context 0x6B7D0
request    id 0x777 / resp 0x7A9; ring_words 0x228; ring_base 0xFEBE486C;
           ring_producer 0xFEBE512E; producer_function 0x78E50; capacity_table 0x2197A;
           request_rule 0x23014 (label 0x36); record_header 0x408
signer_abi freshness_encode 0x8878C; freshness_init 0x8873C;
           auth_trip 0xFEBE5AB4; auth_reset 0xFEBE5AB8;   <-- PLEASE CONFIRM (see caveats)
           command5_sync 0x82402; command5_globals 0xFEBF1398; command5_done 0xFEBF13B4;
           lower_can_write 0x7C042; slot4_config 0x2568C;
           response_handle 0x36; response_controller 0; response_resource 6;
           resource_table 0x21990 (rows 4); diagnostic_tx_table 0x21E98;
           class_route_table 0x21970; diag_primary_global_hth 2;
           route_map_pointer_slot 0x22AB4; route_map 0x22A34;
           lower_online_state_base 0xFEBE54AC; lower_tx_completion 0x7C170;
           response_confirmation_slot 0xFEBE54C2; software_confirmation_handle 0xF0;
           software_confirmation_dispatcher 0x7883C; software_confirmation_noop 0x798DE
memory     layout "resident-prefix-global-tail"; state_base 0xFEBFF9F0 (=RESIDENT_BASE);
           scratch_base 0xFEF07F98; application_rmba_exclusion/table = None
mpu        mpu_table 0x2D020
boot       N/A (bootloader 0x0-0x18000 not in CUW image; resident runs in app foreground)

## Resolver patches applied (all operand-level; see tundra_resolver_patched.py diff)
1. FOREGROUND_SHAPE_SHA256 -> dd76629ee6b9ad4aa20ac1e56ad9785054110d5bccf9260bd018e49f823c6628
2. identity: TSS2.5 uses 8965F app-id (no 8965H); secondary 8A3113402000
3. resolve_idle_fast: same P1M-E TAUJ0 ch3 @0xFFE5001C (stubbed; resident hardcodes counter+threshold)
4. request 0x777 rule: accept word2 in {0x2000, 0x400}  (Tundra uses 0x400)
5. signer_abi: freshness_init = fe-0x50 (TSS3 fe-0x64); auth_trip = gp+s16(freshness_init+6) (TSS3 fe-0x5E)
6. response_handle transmit-resource: row0[:3] in {(13,258,0),(7,258,0)}; row_count 4 (no resource-8 row)
7. response_handle: controller_row = map_pointer_slot+12+controller*8 (TSS3 hardcoded controller 1);
   final route check relaxed to resource==response_resource (Tundra primary diag is controller 0)

## Please confirm (kai) — safety-sensitive / layout-variant items
A. auth_trip/auth_reset 0xFEBE5AB4/0xFEBE5AB8: derived as the movea-after-prologue target in
   freshness_init (0x8873C: prepare; 0x88740 movea -23884,gp,r6). Confirm these are the SecOC
   trip/reset freshness counters (wrong here = resident touches wrong SecOC state on a live rack).
B. memory layout "resident-prefix-global-tail" with application_rmba_exclusion/table = None
   (camry used "sid23-adjacent-local" with an RMBA table). Confirm the build handles this variant
   / that a null RMBA table is expected for this layout.
C. identity secondary 8A3113402000 + f181 taken from the CUW (not an ASCII string in CPU1 image);
   confirm against a live 22 F1 81 read on the rack.
D. idle_fast stubbed: confirm Tundra TAUJ0 ch3 tick period matches the resident's
   TAUJ0_IDLE_MINIMUM_COUNTS=240000 (3ms) assumption, else adjust the resident threshold.
