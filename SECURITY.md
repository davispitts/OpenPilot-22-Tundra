# Safety, security & legal notice

**This project modifies a safety-critical steering ECU. Read this fully.**

## Safety
- All work here targets a **spare EPS on a bench**, with the steering **motor unpowered**.
- A valid signed `STEERING_LKA` (`0x2E4`) frame is a **real steering-torque command**.
  Never inject non-zero torque into an EPS whose motor can drive a steering rack that a
  person, limb, or object is near.
- Validate acceptance with **zero torque / motor unpowered first**. Do not attempt
  motor-powered steering, and never anything on a moving vehicle, until the full pipeline
  has been validated under safe, controlled conditions.
- The RAM-resident signer is **RAM-only by design** and reverts on power cycle. Do not
  convert it to a persistent flash modification without a tested recovery path — a bricked
  EPS means no manual-assist steering.

## Security material in this repo
- `bench/install_signer.py` contains the EPS **security-access secret** for this ECU
  family. It is included because the installer is non-functional without it and it is
  already circulated in this community. It only grants access to an EPS you have **physical
  CAN access to** — i.e. your own vehicle/bench.
- Toyota's **firmware binaries** and the **firmware-decryption keys** are deliberately
  **not** included here. Dump firmware from your own ECU; do not redistribute Toyota's
  copyrighted code or its protection-circumvention keys.

## Legal / ownership
- This is research for running openpilot on **your own vehicle**. Defeating SecOC on an EPS
  you do not own, or using any of this against a vehicle you are not authorized to modify,
  is not supported and may be illegal.
- Modifying ADAS/steering may be illegal to use on public roads in your jurisdiction and
  may void warranties/insurance. You are responsible for compliance.
- Provided as-is, no warranty. You assume all risk.
