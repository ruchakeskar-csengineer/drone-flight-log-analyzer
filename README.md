# Drone Flight-Log Analyzer

A Python tool that reads PX4 (`.ulg`) and ArduPilot (`.bin`) flight logs. The goal is to flag GPS dropouts, battery sag and vibration spikes, and produce a one-page PDF report. See [WHY.md](WHY.md), [HOW.md](HOW.md) and [ROADMAP.md](ROADMAP.md).

**Status: milestone M1 (log readers, config, tests, CI).** No detector, report or web UI exists yet. This is a portfolio project, not production software.

## Setup

Needs Python 3.11 or newer.

```bash
git clone https://github.com/ruchakeskar-csengineer/drone-flight-log-analyzer.git
cd drone-flight-log-analyzer
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[test]"
pytest
```

## Usage

```bash
fla dump tests/data/px4_1.11.2_sample_log_small.ulg      # messages the detectors will use
fla dump --all tests/data/ardupilot_plane_3.8.2_test.bin # every message type in the log
```

`fla dump` prints the firmware, the duration, and for each message its count, first and last time (seconds from the start of the log) and field names. Exit code 0 = read fine, 1 = partial (cut-off) log, 2 = not a flight log.

## Sample logs

Stored in `tests/data/`. Sources, commits and licenses are in [tests/data/README.md](tests/data/README.md):

- ArduPilot: `tests/test.BIN` from [ArduPilot/pymavlink](https://github.com/ArduPilot/pymavlink) (ArduPlane 3.8.2-dev, about 1 s, cut off at 64 KiB)
- PX4: `test/sample_log_small.ulg` (PX4 v1.11.2, real hardware) and `test/sample_px4_events.ulg` (PX4 v1.15.0, simulator) from [PX4/pyulog](https://github.com/PX4/pyulog)

## Settings

All thresholds live in [`src/flight_log_analyzer/config/config.toml`](src/flight_log_analyzer/config/config.toml), each with a comment giving its source. A test fails if a value has no comment.

## Known limitations (M1)

- Only reading and summarizing logs is built. The GPS, battery and vibration detectors, timeline, map, PDF report, web UI, storage and sign-in are not built yet (milestones M2 to M8).
- The ArduPilot sample is very short (about 1 s) and from an old firmware (3.8.2-dev). A longer, recent ArduPilot log is still needed.
- Tested only on the three sample logs above, so other firmware versions may name fields differently. PX4 1.15 already renamed `lat`/`lon`/`alt` in `vehicle_gps_position`.
- PX4 firmware version is decoded from `ver_sw_release`; the byte layout is still to verify against PX4 docs.
