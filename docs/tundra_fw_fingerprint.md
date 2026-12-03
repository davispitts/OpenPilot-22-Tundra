# 2022 Tundra FW fingerprint (collected from the truck, 2026-12-02)

Collected over the comma panda with `device/fingerprint_toyota.py` (22 F181 in extended
session). This is what openpilot matches to recognize the car. Platform family: TSS2.5
SecOC (same as RAV4 Prime / Sienna 4th gen). Part: EPS `89650-0C010` running app
`8965F3401200` / `8965F3402200`.

## FW versions (openpilot FW_VERSIONS format — data after `62 F1 81`)

```
Ecu.engine,    0x700, None : 01 "896630CW0001"
Ecu.transmission, 0x701, None : 02 "8A2100C12200" "895386002000"
Ecu.abs,       0x7B0, None : 01 "F15260C43100"
Ecu.eps,       0x7A1, None : 04 "8965F3401200" "8A3113402000" "8965F3402200" "8A3213402000"
Ecu.srs,       0x780, None : 02 "8917F0C15400" "8917H0C02400"
Ecu.(sas),     0x7B3, None : 01 "8924G0A01100"      # steering angle sensor
Ecu.(meter),   0x7C0, None : 03 "83800AN05102" "83800AN05200" "83800AN05303"
Ecu.fwdCamera, 0x750, 0x6D : 02 "8646F0C13400" "8646G0C15400"
Ecu.fwdRadar,  0x750, 0x0F : 01 "8821F0C13300"
```

Each entry on the wire is the count byte, then N × (12 ASCII chars + 4 NUL). So the EPS
FW byte string is:
`\x04` + `8965F3401200\x00\x00\x00\x00` + `8A3113402000\x00\x00\x00\x00` +
`8965F3402200\x00\x00\x00\x00` + `8A3213402000\x00\x00\x00\x00`

No response (not present on this truck / different addr): engine 0x7E0, trans 0x7E1,
hybrid 0x7E2/0x7D2 (non-hybrid), abs2 0x7D1, dsu/radar 0x791, srs2 0x784.

## Use
Define `CAR.TOYOTA_TUNDRA` in opendbc (ToyotaSecOCPlatformConfig, modeled on RAV4 Prime)
and put these under `FW_VERSIONS[CAR.TOYOTA_TUNDRA]` so openpilot fingerprints the truck
and exits dashcam mode. Then carstate/carcontroller/safety + the resident signing path.
