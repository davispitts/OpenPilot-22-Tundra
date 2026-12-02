# Tundra 8965F3401200 — request-signer contract (DRAFT, derived from Ghidra+objdump)
# Method: adapt kai's TSS3 resolver per-target; every divergence is operand-level.
# gp=0xFEBEB800  tp=0x00023D98   image base 0x0, app 0x18000..0xFFDF0

## execution  [RESOLVED]
coordinator        0x0005D33A
startup_first      0x0005D342
startup_after      0x0005D392
startup_final      0x0006A35A
startup_count      0x14
foreground         0x0005FC4E
foreground_sha256  dd76629ee6b9ad4aa20ac1e56ad9785054110d5bccf9260bd018e49f823c6628
timing_flag        0x0002D2F4
tick_counter       gp-0x746D  (0xFEBE434B)
foreground_calls   0x5EA5A,0x5EF96,0x6B4E8,0x60FDE,0x6B508,0x608C0,0x6B4E8,0x60CE2,0x6B508,0x5EC5E

## identity / tick  [RESOLVED]
app_software_id    8965F3401200   secondary 8A3113402000
tick_flag          0xFFFFB15B bit4  (resident TICK_FLAG_ADDRESS; disp -0x4EA5)

## request  [RESOLVED]  (0x777 rule size 0x400 vs TSS3 0x2000)
ring_words         0x228
ring_base          0xFEBE486C
ring_producer      0xFEBE512E
request_rule       0x00023014  [0x777,0x360000,0x400,0]   label 0x36
request_id/resp    0x777 / 0x7A9

## signer_abi  [MOSTLY]
freshness_encode   0x0008878C   (2 callers 0x88862,0x88CD4)
freshness_init     0x0008873C   (fe-0x50; prefix 800721002436)  [TSS3 uses fe-0x64]
command5_sync      0x00082402
command5_globals   gp+0x5B98    (command5_done gp+0x5BB4, -0x1C)
lower_can_write    0x0007C042   (caller 0x78612; online-state check -0x57A8 present)
slot4_config       0x0002568C
auth_trip/reset    TBD  (freshness state disps; TSS3 at fe-0x5E, Tundra layout shifted +0x14)

## response_handle  [PARTIAL]
diagnostic_tx_table      0x00021E98  [0x7A9,0x7A9,0x7A8,0x7A8] hth 0,0,1,1   [RESOLVED]
transmit_resource_table  0x00021990  rows=4  row0 type=7 (TSS3=13):
                         (7,258,0,48,0)(7,258,3,51,1)(7,2,6,54,2)(7,2,7,55,3)   [RESOLVED]
class_route_row          TBD
lower completion offsets (lower_can_write +0x20/+0x22/+0x12E/+0x34, confirmation prefix)  TBD

## memory  [TBD]  state_base / scratch_base (via command5_globals region)
## receive [TBD]
## mpu [RESOLVED] mpu_table 0x2D020
## boot_handoff  N/A (bootloader 0x0-0x18000 not in CUW image; resident doesn't call it)
## idle_fast  same P1M-E TAUJ0 ch3 @0xFFE5001C (resident hardcodes counter+threshold)

## resolver patches needed (all operand-level):
#  FOREGROUND_SHAPE_SHA256 -> dd76629e..
#  identity: accept 8965F app-id scheme (no 8965H)
#  request rule: accept word2 in {0x2000,0x400}
#  signer_abi freshness_init: fe-0x50 (not fe-0x64); auth_trip offset +0x14
#  response_handle transmit-resource row0[0]: accept 7 (not 13); row_count 4
