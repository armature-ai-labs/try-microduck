# duck-c4ef calibration — 2026-12-17

Armature Duck 2.0 (MicroDuck) `duck-c4ef`: Radxa Zero 3W + Pollen `elec_RPI_Robot_HAT` (ASE01187-D1), 15x Feetech HD-1910 (fw 3.46) on `/dev/ttyS2` @ 1 Mbps, bus IMU `IMU_TO_DXL` (ID 200, LSM6DSV16X, legacy profile).
Written to robotd via Studio Onboarding Step 3 ("Written to robotd: 15 servos calibrated and IMU verified") at about 12:52 IST. robotd now runs in motion mode.

## Files

| File | Source on the duck | What it is |
|---|---|---|
| `hd1910-calibration.toml` | `/etc/robot/feetech-ft5/hd1910-calibration.toml` | Active robotd calibration: `motion_enabled = true`, 15/15 joints `calibrated = true` (zero_raw 2048, direction -1, standard limits), verified IMU mount |
| `robotd.toml` | `/etc/robot/feetech-ft5/robotd.toml` | robotd runtime config (bus, 50 Hz control, policies, gain 5) — unchanged today, kept for reference |
| `servo-centered.json` | `/var/lib/microduck-studio/servo-centered.json` | Studio record of the 15 servo zero events |
| `eeprom-backups/*.json` | `/var/lib/microduck-studio/servo-calib/` | Studio EEPROM backups taken **before** the final zero writes (14:02 and 14:03 duck time = 11:32/11:33 IST), for rollback |

## Joint zeros

- All 15 servos zeroed to raw 2048 in Studio (Servos → Calibrate All) with the duck standing, legs straight, feet flat, head held level, beak closed. Changes were ≤ 6.4° for legs, neck, head roll and mouth, and 7.5° / 4.0° for head pitch / yaw.
- Check: in robotd's commissioning HOME stance the max joint error is 0.5–2.5°, and the left/right legs are mirror images.
- **Known issue:** ID 30 (neck pitch) and ID 23 (left knee, replacement servo) have EEPROM offsets at the ±2047 limit (wrapped: 30 → −1948, 23 → −1995). Their horns are fitted about half a turn off centre. Refit the horns near the servo centre and re-zero them before trusting large neck or knee motion.

## IMU mount (bus IMU, ID 200)

- Board mounted square in the torso: chip X → right, chip Y → down, chip Z → forward (four coarse solves agreed).
- Final mount from Studio's 4-direction **Standing Calibration** (grade "good"):
  `imu_mount_quat = [0.51654, -0.53870, 0.51610, -0.42028]` (w, x, y, z), `imu_mount_verified = true`
  Quality: front/back pair 2.34°, left/right pair 6.32°, cross 1.03°, max skew 3.67°, yaw uncertainty 0.51°. Standing tilt 1.47°. Difference from the earlier hand-held coarse mount: 2.1°.
- Ideal square mount for reference: `[0.5, -0.5, 0.5, -0.5]`.

## Things learned (see also the project fault log)

- Servo read errors under robotd (`Sync Read timeout`, mostly ID 13) were **not wiring**. They came from Studio running at its `CPUQuota=60%` cap during an IMU-page calibration session, which starved robotd's 50 Hz bus reads (15-servo reads stalling up to 162 ms). Keep one Studio tab open and leave the IMU page when finished.
- "Hand Back to robotd" always relaxes all servos on this image (the no-relax handover in `zzzz-studio-bus.conf` is commented out), and is a two-step button.
- Studio's saved `Stand` pose (`servo-poses/Stand-2026-12-11.json`) is invalid after the servo replacements (left knee +112°, mouth +116°). Do not play it. Rebuild it from the official Stand keyframe.

## Restore

Copy `hd1910-calibration.toml` back to `/etc/robot/feetech-ft5/` (root) and restart robotd. The servo zero offsets themselves live in each servo's EEPROM. Use the `eeprom-backups` only to roll those back.
