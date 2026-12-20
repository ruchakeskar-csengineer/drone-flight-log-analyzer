# HOW: Architecture, Data Model, Detectors, Testing

**Status:** Draft v0.1, waiting for review | **Date:** 2026-11-01

Items marked *(verify)* are not yet confirmed. **Milestone M1 is where we check every field name** by reading real logs with the official tools (see section 2.3).

---

## 1. Architecture: four layers

```
  flight.bin  or  flight.ulg
        │
        ▼
 ┌──────────────────────┐  Format-specific code lives ONLY here
 │ 1. PARSER layer      │  pymavlink (.bin) · pyulog (.ulg)
 └──────────┬───────────┘
            │  NormalizedFlight  (same shape for both formats)
            ▼
 ┌──────────────────────┐  Never sees file formats
 │ 2. DETECTOR layer    │  gps_dropout · battery_sag · vibration_spike
 └──────────┬───────────┘
            │  list of Event objects
            ▼
 ┌──────────────────────┐  Timeline · map (folium) · PDF (reportlab)
 │ 3. REPORT layer      │
 └──────────┬───────────┘
            ▼
 ┌──────────────────────┐  Streamlit upload page (M7)
 │ 4. UI layer          │  and a command-line tool: fla analyze flight.bin
 └──────────────────────┘
```

**Rules:**
- Data flows one way, from top to bottom.
- The UI and the command line call the same functions.
- Thresholds come from a config file and are passed in. Detectors never hard-code them.

## 2. Data model

### 2.1 `NormalizedFlight`: what every detector reads

Parsers produce this object for both formats. Detectors read only this object.

| Table | Columns (SI units) | Notes |
|---|---|---|
| `meta` | source_format, firmware_name, firmware_version, vehicle_type, duration_s, warnings[] | Warnings record anything skipped |
| `gps` | t_s, fix_type, num_sats, lat_deg, lon_deg, alt_m, hdop | Fix type on one shared 0-6 scale |
| `battery` | t_s, battery_id, voltage_v, current_a | One row per sample per battery |
| `vibration` | t_s, vib_x, vib_y, vib_z (m/s²), clip_count | Vibration per axis |
| `modes` | t_s, mode_name | Flight-mode changes |

**Rules:**
- `t_s` = seconds since the first message in the log. The raw timestamp is kept as `t_raw_us`.
- A missing value is **NaN, never 0**. A 0 V reading looks like a dead battery and causes false alarms.
- Rows are sorted by time. Duplicate or backwards timestamps are noted in `meta.warnings`.
- Every **Event** has: `type`, `start_s`, `end_s`, `duration_s`, `severity` (low / medium / high), `lat_deg`, `lon_deg`, `flight_mode`, and `details` (a dictionary of detector-specific values).

### 2.2 Field mapping (first draft)

| Normalized field | ArduPilot `.bin` (message.field) | PX4 `.ulg` (topic.field) |
|---|---|---|
| `gps.fix_type` | `GPS.Status` *(verify)* | `vehicle_gps_position.fix_type` *(verify)* |
| `gps.num_sats` | `GPS.NSats` *(verify)* | `vehicle_gps_position.satellites_used` *(verify)* |
| `gps.lat_deg` | `GPS.Lat` (already degrees) *(verify)* | `vehicle_gps_position.lat` ÷ 1e7 *(verify)* |
| `gps.lon_deg` | `GPS.Lng` *(verify)* | `vehicle_gps_position.lon` ÷ 1e7 *(verify)* |
| `gps.alt_m` | `GPS.Alt` *(verify)* | `vehicle_gps_position.alt` ÷ 1000 (stored in mm) *(verify)* |
| `battery.voltage_v` | `BAT.Volt` *(verify)* | `battery_status.voltage_v` *(verify)* |
| `battery.current_a` | `BAT.Curr` *(verify)* | `battery_status.current_a` *(verify)* |
| `vibration.*` | `VIBE.VibeX`, `VibeY`, `VibeZ`, `Clip0`–`Clip2` *(verify)* | Not logged directly. Computed from `sensor_combined.accelerometer_m_s2` (see 3.3) *(verify)* |
| `modes.mode_name` | `MODE.Mode` *(verify)* | `vehicle_status.nav_state`, mapped with a lookup table *(verify)* |

### 2.3 How we verify the table (M1 task)

- **ArduPilot:** run `mavlogdump.py --types GPS,BAT,VIBE,MODE sample.bin` (part of pymavlink) and compare the output with our parser for 5 random rows.
- **PX4:** run `ulog_info sample.ulg` and `ulog2csv sample.ulg` (both part of pyulog) and compare the same way.
- If a field name differs, we update this table, not the code guess.

## 3. Detectors

Each detector has this signature:
`detect_X(flight: NormalizedFlight, cfg: XConfig) -> list[Event]`

Its `cfg` is a dataclass loaded from `config.toml`. The detector also returns a status: **ran**, or **skipped** with a reason (for example, "no BAT messages"). A skipped check is never reported as a passed check.

### 3.1 GPS dropout

| Item | Detail |
|---|---|
| **Input fields** | `gps.fix_type` (`GPS.Status` / `vehicle_gps_position.fix_type`), `gps.num_sats`, `gps.lat_deg`, `gps.lon_deg` |
| **Detection rule** | Start an event when `fix_type < 3` (no 3D fix). End it when `fix_type >= 3` again. Keep events lasting at least `min_duration_s`. |
| **Default threshold** | `min_duration_s = 1.0` |
| **Why this value** | A 3D fix (position from at least four satellites) is what navigation needs. Dropouts under about 1 s are common and usually harmless because the navigation filter can coast briefly. This is a starting point; verify it against the EKF GPS-timeout behavior of the firmware version we test *(verify)*. |
| **Severity** | low < 2 s · medium 2–10 s · high > 10 s. These are starting bands to tune with real flights. |
| **Output fields** | `start_s`, `end_s`, `duration_s`, `severity`, last good `lat_deg` / `lon_deg` before the dropout, `flight_mode` at start, `min_num_sats` during the event |
| **Known limitations** | GPS messages arrive at roughly 5–10 Hz *(verify)*, so timing is only accurate to about 0.1–0.2 s. The position is the **last known** fix, not the true position. The rule checks only the first GPS instance. A dropout may not affect flight, if the controller used another sensor. |

### 3.2 Battery sag

| Item | Detail |
|---|---|
| **Input fields** | `battery.voltage_v` (`BAT.Volt` / `battery_status.voltage_v`), `battery.current_a` (`BAT.Curr` / `battery_status.current_a`), `battery.battery_id`. Config input: `cell_count` (required). |
| **Per-cell voltage** | `voltage_v ÷ cell_count` |
| **Rule A: low voltage under load** | Event when per-cell voltage < `low_cell_v` **and** `current_a >= min_current_a` for at least `min_duration_s`. |
| **Rule B: sag drop** | Event when per-cell voltage falls by at least `sag_drop_cell_v` within `sag_window_s` while current is at or above `min_current_a`. |
| **Default thresholds** | `low_cell_v = 3.5` · `min_current_a = 2.0` · `min_duration_s = 2.0` · `sag_drop_cell_v = 0.3` · `sag_window_s = 2.0` |
| **Why these values** | 3.5 V per cell is a common low-voltage cutoff for LiPo packs under load *(verify against your pack's datasheet; packs differ)*. `min_current_a` filters out sensor noise on the ground. 0.3 V per cell in 2 s is a guess for "too large a drop at steady current", to be checked with a bench test *(verify)*. |
| **Severity** | medium = Rule A, sustained. high = per-cell voltage below 3.3 V *(verify)*. low = Rule B only. |
| **Output fields** | `start_s`, `end_s`, `duration_s`, `min_cell_v`, `peak_current_a`, `severity`, `flight_mode`, `lat_deg`, `lon_deg` |
| **Known limitations** | The user **must enter the cell count**. We will not guess it from voltage, because a wrong guess gives silent wrong results. Voltage always drops under load, so events are flags, not verdicts. If the current sensor is missing (`current_a` = 0), only the voltage-based rule works. Multiple batteries are reported by `battery_id`. |

### 3.3 Vibration spike

**Background:** Accelerometers measure acceleration in m/s². Rapid shaking from unbalanced propellers or loose mounts shows up as high readings. **Clipping** means the sensor hit its maximum reading and lost data.

| Item | Detail |
|---|---|
| **Input fields (ArduPilot)** | `VIBE.VibeX`, `VibeY`, `VibeZ` (m/s²) and `VIBE.Clip0`–`Clip2` *(verify)* |
| **Input fields (PX4)** | No vibration message by default. Compute it from `sensor_combined.accelerometer_m_s2` *(verify)*: high-pass filter each axis, then take the RMS over a 1 s window. If `vehicle_imu_status` logs a vibration metric, use that instead *(verify)*. |
| **Detection rule** | Event when any axis is at or above `threshold_m_s2` for at least `min_duration_s`, **or** `clip_count` increases during the window. |
| **Default thresholds** | `threshold_m_s2 = 30` · `min_duration_s = 0.5` |
| **Why these values** | ArduPilot's vibration guidance treats values below about 30 m/s² as acceptable and above about 60 m/s² as a problem *(verify against the current ArduPilot wiki)*. The 0.5 s minimum ignores single-sample noise. PX4's computed metric is on a different scale, so PX4 thresholds need their own calibration *(verify)*. |
| **Severity** | medium = 30–60 m/s². high = above 60 m/s² or any clipping. |
| **Output fields** | `start_s`, `end_s`, `duration_s`, `peak_m_s2`, `axis`, `clip_count_delta`, `severity`, `flight_mode`, `lat_deg`, `lon_deg` |
| **Known limitations** | Landing impacts and sudden stick input can look like vibration, so events are **candidates** to review. Results depend on how the sensor is mounted. ArduPilot's VIBE logging rate may be low *(verify)*. The PX4 estimate is not the same measurement as ArduPilot's. The MVP does no frequency (FFT) analysis, so it cannot identify a propeller imbalance frequency. PX4 vibration is marked **experimental** in the report until calibrated. |

## 4. Error handling

| Situation | What the code does | What the user sees |
|---|---|---|
| Truncated or corrupt file | Keep all data read before the error. Record a warning with the last good timestamp. | "Partial log: data until 312 s; file ended unexpectedly." |
| Not a flight log | Check file header bytes before parsing *(verify exact header bytes for each format)* | Clear error message, no crash |
| Required message missing (for example no `BAT`) | Detector returns **skipped** with reason | "Battery check skipped: no BAT messages in this log" |
| Unsupported firmware version | Parse best-effort. Mark the version as untested in `meta`. | Warning banner on the report |
| Timestamps go backwards, or large gaps | Sort rows. Record gaps above 1 s as warnings. | Warning list |
| Zero messages for a detector's input | Detector returns skipped | "No GPS data, GPS check not run" |
| Unexpected exception inside one detector | Catch it, log the traceback, run the other detectors | That check shows "error" in the report |

**Golden rule:** A skipped or failed check must never look like a passed check.

## 5. Testing strategy

| Layer | What it tests | Example |
|---|---|---|
| **1. Unit tests on synthetic data** | Each detector rule on hand-made `NormalizedFlight` objects. Fast, many cases. | Inject `fix_type = 1` from t = 60 s to 63 s. Expect 1 event, start 60.0 ± 0.5 s, duration 3.0 ± 0.3 s. |
| **2. Synthetic flights with known faults** | Full pipeline on realistic flights. A script writes faults at known times to `fixtures/synthetic/`. | Five GPS faults, three battery sags, two vibration bursts, plus one clean flight that must produce **zero** events. |
| **3. One real sample log per format** | Parser runs on real data. Detectors run without error. Event count matches a hand-checked result. | One ArduPilot `.bin` and one PX4 `.ulg`, from public sample sets *(verify licensing and size before committing them)* |
| **4. Parser mapping tests** | Parsed values match the official tool output (section 2.3) | Compare 5 random rows against `mavlogdump` / `ulog2csv` |

**Tolerances:** start time ±0.5 s, duration ±10%.
**Tool:** pytest. Runs locally in M2 onward. GitHub Actions is a stretch goal.

## 6. Folder structure

```
flight-log-analyzer/
├── README.md              (M8)
├── WHY.md  HOW.md  ROADMAP.md
├── pyproject.toml         dependencies, Python 3.11+
├── config.toml            default thresholds (every value has a comment)
├── src/flight_log_analyzer/
│   ├── models.py          NormalizedFlight, Event dataclasses
│   ├── config.py          loads config.toml into dataclasses
│   ├── parsers/
│   │   ├── ardupilot.py   .bin via pymavlink
│   │   └── px4.py         .ulg via pyulog
│   ├── detectors/
│   │   ├── gps_dropout.py
│   │   ├── battery_sag.py
│   │   └── vibration_spike.py
│   ├── report/
│   │   ├── timeline.py
│   │   ├── map.py         folium
│   │   └── pdf.py         reportlab
│   ├── ui/app.py          Streamlit (M7)
│   └── cli.py             command-line entry point
├── tests/
│   ├── unit/
│   ├── synthetic/         generator script + faults.json (expected answers)
│   └── real/              sample logs, or a download script if too large
└── docs/                  screenshots, demo GIF
```

## 7. Glossary (for beginners)

| Term | Plain-English meaning |
|---|---|
| **Flight log** | A recording of sensor readings and controller decisions during one flight |
| **ArduPilot** | Open-source drone firmware. Its logs are `.bin` files (DataFlash format). |
| **PX4** | Another open-source drone firmware. Its logs are `.ulg` files (ULog format). |
| **Message / topic** | One type of record in a log. ArduPilot calls them messages (`GPS`); PX4 calls them topics (`vehicle_gps_position`). |
| **MAVLink** | The messaging protocol drones and ground stations use to talk. pymavlink is the Python library that reads ArduPilot logs. |
| **pyulog** | The Python library that reads PX4 `.ulg` logs |
| **GPS fix type** | How good the GPS position is. 0 or 1 = no fix. 2 = 2D (no reliable altitude). 3 = 3D (usable). Higher values mean augmented fixes (DGPS, RTK). *(verify numbering per firmware)* |
| **Satellites (num_sats)** | How many satellites the GPS receiver uses. More is usually better. |
| **HDOP** | Horizontal dilution of precision. Lower is better, because it reflects satellite geometry. Under about 2 is generally good. |
| **Dropout** | A short loss of signal or data |
| **EKF (Extended Kalman Filter)** | The flight controller's estimator. It combines GPS, IMU, and barometer readings into one estimate of position and attitude. |
| **IMU** | Inertial measurement unit: a chip with an accelerometer and a gyroscope |
| **Accelerometer** | Measures acceleration in m/s². Shaking shows up here. |
| **Gyroscope** | Measures rotation speed |
| **VIBE** | ArduPilot's vibration message, giving vibration per axis |
| **Clipping** | The sensor hit its maximum reading, so some data was lost |
| **sensor_combined** | A PX4 topic that bundles gyroscope and accelerometer readings at high rate |
| **Axes X, Y, Z (body frame)** | X points forward, Y to the right, Z down, relative to the drone *(verify)* |
| **Battery sag** | Voltage drops when the motors draw more current |
| **LiPo cell and cell count** | A LiPo pack is several cells in series, each about 3.7 V nominal (3.0–4.2 V range). A "4S" pack has 4 cells, so about 14.8 V nominal. |
| **Per-cell voltage** | Pack voltage divided by cell count |
| **Flight mode** | The drone's current behavior, such as Stabilize, Loiter, Auto, or RTL (return to launch) |
| **Timestamp (µs)** | Logs record time in microseconds since startup |
| **Severity** | Our rating of an event as low, medium, or high. It is a guide, not a safety verdict. |
