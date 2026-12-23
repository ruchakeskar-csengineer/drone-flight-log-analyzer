# Drone Flight-Log Analyzer

A Python tool that reads PX4 (`.ulg`) and ArduPilot (`.bin`) flight logs. The goal is to flag GPS dropouts, battery sag and vibration spikes, and produce a one-page PDF report. See [WHY.md](WHY.md), [HOW.md](HOW.md) and [ROADMAP.md](ROADMAP.md).

**Status: milestone M6 (log readers, three checks, an HTML report with fault list, timeline and map, and a one-page PDF report).** Both reports show the file hash, the severity and reasons for each fault, and a cross-check. The web UI is not built yet. This is a portfolio project, not production software.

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
fla analyze flight.ulg             # run all checks, write flight_report.html
fla analyze flight.bin --cells 4   # ArduPilot: enter the battery cells in series (4 for a "4S" pack)
fla report flight.bin --cells 4 --out report.pdf   # the same checks, as a one-page PDF
```

If the terminal cannot find `fla`, use `python -m flight_log_analyzer.cli` instead.

`fla analyze` prints the faults and writes one HTML file with the checks, a timeline, the fault list and a map. For two different batteries use `--cells 1=6,2=12`. Without a cell count the battery check is skipped, and the report says so. Exit code 0 = fine, 1 = partial log, a check stopped with an error, or the cross-check found a mismatch or could not run, 2 = the log could not be read or the report could not be written.

`fla report` runs the same checks and has the same exit codes, but writes one A4 page for printing or sending: the file's hash, the result of each check with the limits used, the faults with severity and reasons, the cross-check in one line, warnings and limitations. Without `--out` it writes `flight_report.pdf`. Severity is a word on a shade of grey, so it reads in black and white.

- **Always one page.** If there are too many faults to fit, the page shows the most severe ones and says how many are missing. The HTML report has them all.
- **No map or timeline in the PDF.** It gives each fault's last known position as coordinates. Anyone you send it to can see them.

**Map background.** The map needs internet. OpenStreetMap refuses its street pictures to pages opened straight from a file, so you see the path and markers on grey. To see the streets, run `python -m http.server --bind 127.0.0.1` in the report's folder and open `http://localhost:8000/flight_report.html`.

**Privacy.** The street pictures tell OpenStreetMap roughly where the drone flew. Use `--no-map-background` to leave them out.

### What the report tells you about itself

- **Source file and hash.** The report names the file, its size and its SHA-256 hash, a fingerprint that changes if one byte of the file changes. Check it yourself with `sha256sum flight.bin` (Windows: `certutil -hashfile flight.bin SHA256`). It shows which file the report was made from. It does not show who made the log or whether it was edited before.
- **Severity.** Each fault is low, medium or high. Which finding gives which level is set in `config.toml`. If several apply, the worst counts. The idea of grading log findings by severity comes from [DroLoVe](https://doi.org/10.1109/ACCESS.2024.3396926), which does it with a trained model on DJI log messages. We use fixed rules.
- **Why each fault was flagged (rule-based explainability).** For every fault the report lists each comparison: the measured value, the limit, the name of the setting, and the reading in the log with its timestamp. There is no machine learning here, so there is no model to interpret: the reasons are the numbers the check itself used.
- **Cross-check.** The log is read a second time with pymavlink or pyulog alone, and every GPS, battery and vibration reading the checks used is compared. A mismatch is shown at the top of the report. On the three sample logs there are none (128, 5,446 and 33,935 values).

**What the cross-check does not prove.** Our readers use the same two libraries, so a bug inside them stays hidden. The libraries do not look for faults, so it says nothing about whether the rules are right. Flight mode names and the vibration we compute for PX4 are not covered.

```bash
fla dump tests/data/px4_1.11.2_sample_log_small.ulg      # messages the detectors will use
fla dump --all tests/data/ardupilot_plane_3.8.2_test.bin # every message type in the log
```

`fla dump` prints the firmware, the duration, and for each message its count, first and last time (seconds from the start of the log) and field names. Exit code 0 = read fine, 1 = partial (cut-off) log, 2 = not a flight log.

### GPS dropout check

```python
from flight_log_analyzer.config import load_config
from flight_log_analyzer.detectors import detect_gps_dropout
from flight_log_analyzer.parser import load_flight

config = load_config()
flight = load_flight("flight.ulg", config.parser.gap_warning_s)
result = detect_gps_dropout(flight, config.gps_dropout)
print(result.status, result.reason)
for event in result.events:
    print(event)
```

- **Checks:** periods of at least 1 s where the GPS has no 3D fix (fix type below 3) or fewer than 6 satellites. Each event has its time, severity, flight mode, last good position and the reason.
- **Does not check:** position jumps or spoofing, GPS accuracy (HDOP), a second GPS receiver, or whether the dropout affected the flight. If GPS messages stop completely, you get a warning, not an event.
- `skipped` means the check could not run. It never means "no faults".

### Battery sag check

```python
from flight_log_analyzer.detectors import detect_battery_sag

# config and flight as above. PX4 logs give the number of battery cells if the pilot set it:
result = detect_battery_sag(flight, config.battery_sag)
# ArduPilot logs do not, so enter it (4 for a "4S" pack, or {1: 6, 2: 12} for two batteries):
result = detect_battery_sag(flight, config.battery_sag, cell_count=4)
print(result.status, result.reason, result.notes)
```

- **Checks, under load (2 A or more):** voltage below 3.5 V per cell for at least 2 s, and a sudden drop of 0.3 V per cell or more within 2 s. Every battery in the log is checked.
- **Does not check:** whether the cell count is right, from the log or entered (only a value that is much too small is noticed), single cells, remaining capacity, battery health or temperature, or a battery that disconnects in flight.
- If the log and the entered cell count disagree, the log is used and `notes` says so.
- Read `notes`: without current data only the low-voltage rule runs, and the notes say so.

### Vibration check

```python
from flight_log_analyzer.detectors import detect_vibration_spike

result = detect_vibration_spike(flight, config.vibration)  # config and flight as above
print(result.status, result.reason, result.notes)
```

- **Checks:** vibration of 30 m/s² or more on any axis for at least 0.5 s, and clipping (the sensor hit its maximum reading). Each event has the flight mode, the peak, its axis and the number of clips.
- **ArduPilot** logs vibration levels itself (`VIBE` messages). **PX4** does not, so they are computed from the accelerometer. PX4 results are **experimental**: the limits come from ArduPilot's guide and are not calibrated for PX4.
- **Does not check:** the cause, the vibration frequency, or whether a spike was just a hard landing. In PX4 logs, fast shaking (about 100 Hz and up) can read too low or be missed.

## Sample logs

Stored in `tests/data/`. Sources, commits and licenses are in [tests/data/README.md](tests/data/README.md):

- ArduPilot: `tests/test.BIN` from [ArduPilot/pymavlink](https://github.com/ArduPilot/pymavlink) (ArduPlane 3.8.2-dev, about 1 s, cut off at 64 KiB)
- PX4: `test/sample_log_small.ulg` (PX4 v1.11.2, real hardware) and `test/sample_px4_events.ulg` (PX4 v1.15.0, simulator) from [PX4/pyulog](https://github.com/PX4/pyulog)

## Settings

All thresholds live in [`src/flight_log_analyzer/config/config.toml`](src/flight_log_analyzer/config/config.toml), each with a comment giving its source. A test fails if a value has no comment.

## Known limitations (M6)

- The web UI, storage and sign-in are not built yet (milestones M7 and M8).
- The PDF says "Generated by: [App name]", because the app has no name yet (`report.app_name` in `config.toml`).
- The PDF fonts only cover Western European letters. Others, for example Hindi in a file name, are printed as codes such as `\u0909`. Very long names, notes and warnings are cut, and the page marks where.
- **The report has not been tried on a real flight with faults.** The two real sample logs give a report with no faults. Fault bars and map markers were checked on synthetic flights, and the simulator log shows one fault without a position.
- If GPS messages pause, the path on the map runs straight across the pause.
- **The GPS check has not been proven on a real dropout.** It was tested on synthetic flights and on a real PX4 log with a fault written into it. The two real sample logs contain no dropout, and together they hold under 8 s of data.
- GPS readings come about every 0.2 s, so faults of 1 to 2 s are sometimes missed or measured with more than 10% error. The receiver's normal start-up search is reported as a dropout if it is in the log.
- **The battery check has not been proven on a real sag.** It was tested on synthetic flights and on a real PX4 log with a fault written into it. The real sample logs contain no sag. About half of the sags of 1 to 2 s are missed, because the low-voltage rule needs 2 s.
- The 0.3 V sudden-drop limit is a starting guess. A hard climb with a healthy pack may trigger it.
- **The vibration check has not been proven on real strong vibration.** It was tested on synthetic flights and on a real PX4 log with shaking written into it. The real sample logs contain no strong vibration.
- **The length of short vibration bursts is unreliable.** Synthetic bursts of 1 to 2 s were all found, but the measured length was within 10% for only 138 of 200 (ArduPilot) and 95 of 200 (PX4). From 2 s up it was 200 of 200 for both.
- The ArduPilot sample is very short (about 1 s) and from an old firmware (3.8.2-dev). A longer, recent ArduPilot log is still needed.
- Tested only on the three sample logs above, so other firmware versions may name fields differently. PX4 1.15 already renamed `lat`/`lon`/`alt` in `vehicle_gps_position`.
- PX4 firmware version is decoded from `ver_sw_release`; the byte layout is still to verify against PX4 docs.
