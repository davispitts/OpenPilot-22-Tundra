# Tundra RAM-resident SecOC request-signer

Built on **[kaikozlov/ghidra_rh850](https://github.com/kaikozlov/ghidra_rh850)** (kai's
RH850 signer framework + resolver). That framework is **not vendored here**; clone it and
apply the Tundra-specific changes below.

## Target
- EPS `8965F3401200` (CPU11) / `8965F3402200` (CPU12), cal variant `8A3113405000`
- Dual-CPU RH850 P1M-E. SecOC key HSM-resident (not extractable).

## Tundra-specific changes on top of kai's framework
1. **Resolver port** — accept the Tundra prologue variants (F181-callback, boot-handoff,
   `0x777`-rule). See `docs/RESIDENT_PORT_STATUS.md` and
   `docs/TUNDRA_SIGNER_CONFIG_FINAL.md` for the exact resolver-rule / boot-handoff head
   bytes and the `8A3113405000` secondary SW-ID patch at `0x17DC0`.
2. **General TSS2.5 + sync signer retarget** — the signer's CMAC-input assembly
   (`tss3_request_signer_helper.c`, the sign block that originally set
   `input=&scratch->data_id; input_length=36`) becomes:

```c
if (scratch->application[0] == 0x00u && scratch->application[1] == 0x0Fu) {
    /* SECOC_SYNCHRONIZATION sync-MAC: host pre-builds the 7-byte to_auth
       [id=0x000f][trip16][reset20>>4 as 3B] into application[0..6]; sign it
       verbatim, no freshness append (matches opendbc build_sync_mac). */
    globals->input = (uint8_t *)&scratch->application[0];
    globals->input_length = 7;
} else {
    /* general TSS2.5 SecOC: host puts [CAN_ID][payload4] in application[0..5];
       resident appends its own 6-byte full freshness at application[6..11];
       CMAC input = application[0..11] = [CAN_ID][payload4][freshness6]. */
    unsigned fi;
    for (fi = 0; fi < 6u; ++fi)
        scratch->application[6u + fi] = scratch->encoded_freshness[fi];
    globals->input = (uint8_t *)&scratch->application[0];
    globals->input_length = 12;
}
```

This reuses the freed `scratch->freshness` slot, so **no struct-layout or resolver change**
is needed, and the compiled helper fits the universal layout budget.

## Build
Resolve against the ECU's 1 MiB CodeFlash image (dump your own; not shipped here), then:

```
uv run --locked python -m tools.targets.tss3.builders.build_tss3_request_signer \
    --codeflash <your_tundra_1mib.bin> --output-dir resident/build
```

Produces `tss3_8965F3401200_request_signer_payload.bin`, which `bench/install_signer.py`
uploads (set `RESIDENT_PAYLOAD` or drop it at `resident/build/`).
