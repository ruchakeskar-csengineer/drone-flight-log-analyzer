# Sample logs

Public logs used by the tests. Each one was copied unchanged from the repository below.

| File | Firmware | Source (repository, path, commit) | License | Notes |
|---|---|---|---|---|
| `ardupilot_plane_3.8.2_test.bin` | ArduPlane V3.8.2-dev, fixed wing | [ArduPilot/pymavlink](https://github.com/ArduPilot/pymavlink) `tests/test.BIN` @ `9c0d4c99` | pymavlink is LGPL-3.0 with an MIT exception for generated code (see `COPYING-pymavlink.txt`). The license of the test log itself is not stated separately *(to verify)*. | Real log, but only about 1 s long and cut at exactly 64 KiB, so the reader reports it as a partial log. |
| `px4_1.11.2_sample_log_small.ulg` | PX4 v1.11.2, CubeOrange board | [PX4/pyulog](https://github.com/PX4/pyulog) `test/sample_log_small.ulg` @ `07efc5ba` | BSD-3-Clause, Copyright (c) 2016, PX4 Pro Drone Autopilot (see `LICENSE-pyulog.md`) | Real hardware log. Sensor data covers about 6.5 s (takeoff and landing); one `mission` record is stamped at 1174 s. |
| `px4_1.15.0_sample_px4_events.ulg` | PX4 v1.15.0, simulator (SITL) | [PX4/pyulog](https://github.com/PX4/pyulog) `test/sample_px4_events.ulg` @ `07efc5ba` | BSD-3-Clause, as above | **Simulated** flight, not a real one. Kept because PX4 1.15 renamed the GPS position fields. |

SHA-256 checksums:

```
a51f040b2ad7f55185c1da5705f226f51469b86562c4ff76d05c99e0e52c2bf4  ardupilot_plane_3.8.2_test.bin
68d1020f688109f027dba08d2950247cc0ae34aaefdcf37e4a7d60838f3e1aa3  px4_1.11.2_sample_log_small.ulg
4b43a23a7b7f649004facba5c7835d800bbc8cc13e71cbc96678d971451e3d7e  px4_1.15.0_sample_px4_events.ulg
```
