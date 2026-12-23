# HOW: Architecture, Data Model, Detectors, Testing

**Status:** Draft v0.2, waiting for review | **Date:** 2026-12-20

**What changed in v0.2:** a storage layer (SQLite), a TOML config file, Google sign-in, per-user report lists with an owner admin view, personalized PDFs ("Requested by" email and app name), a satellite-count GPS rule, hosting with Docker, CI on every push, and a privacy-first upload flow. New or changed parts: sections 1, 3 (config), 4, 5, 6, new section 7, and the glossary (now section 8).

Items marked *(verify)* are not yet confirmed. **Milestone M1 is where we check every field name** by reading real logs with the official tools (see section 2.3).

---

## 1. Architecture: five layers

```
  flight.bin  or  flight.ulg   (uploaded; held in a temporary file only)
        │
        ▼
 ┌──────────────────────┐  Format-specific code lives ONLY here
 │ 1. PARSER layer      │  pymavlink (.bin) · pyulog (.ulg)
 └──────────┬───────────┘
            │  NormalizedFlight  (same shape for both formats)
            │  → temporary raw file is deleted here
            ▼
 ┌──────────────────────┐  Never sees file formats
 │ 2. DETECTOR layer    │  gps_dropout · battery_sag · vibration_spike
 └──────────┬───────────┘
            │  list of Event objects
            ▼
 ┌──────────────────────┐  Timeline · map (folium) · PDF (reportlab)
 │ 3. REPORT layer      │
 └──────────┬───────────┘
            │  PDF bytes + short summary
            ▼
 ┌──────────────────────┐  SQLite: saves report + summary, never the raw log
 │ 4. STORAGE layer     │  per-user report lists; optional auto-delete
 └──────────┬───────────┘
            ▼
 ┌──────────────────────┐  Streamlit: privacy note, upload, fault list, map,
 │ 5. UI layer          │  Google sign-in, PDF download, my reports, admin
 └──────────────────────┘  and a command-line tool: fla analyze flight.bin
```

**Rules:**
- Data flows one way, from top to bottom.
- The UI and the command line call the same functions. The command line does not need the storage layer; it writes the PDF to disk.
- Thresholds and the retention period come from one config file (`config.toml`) and are passed in. Detectors never hard-code them.
- **The raw log never reaches the storage layer.** It lives only in a temporary file that is deleted as soon as parsing ends, even if parsing fails.

## 2. Data model

### 2.1 `NormalizedFlight`: what every detector reads

Parsers produce this object for both formats. Detectors read only this object.

| Table | Columns (SI units) | Notes |
|---|---|---|
| `meta` | source_format, firmware_name, firmware_version, vehicle_type, duration_s, warnings[], partial | Warnings record anything skipped. `partial` = the file was cut off or damaged |
| `gps` | t_s, fix_type, num_sats, lat_deg, lon_deg, alt_m, hdop | Fix type 0-6 means the same in both formats; PX4 can also log 8 = extrapolated (section 3.1) |
| `battery` | t_s, battery_id, voltage_v, current_a, cell_count | One row per sample per battery. `battery_id` counts from 1 in both formats. `cell_count` is empty if the log does not give it |
| `vibration` | t_s, imu, vib_x, vib_y, vib_z (m/s²), clip_count | Vibration levels per axis, as logged by ArduPilot. `imu` counts from 1. Empty for PX4 |
| `accel` | t_s, x, y, z (m/s²), clipped | Raw accelerometer readings, PX4 only. The detector computes vibration from them. Stored as columns, because there are hundreds per second |
| `modes` | t_s, mode_name | Flight-mode changes |

**Rules:**
- **Built (M4):** all tables, in `models.py`, filled by `parser/` (shared helpers in `parser/normalize.py`).
- `t_s` = seconds since the first message in the log. The raw timestamp is kept as `t_raw_us`.
- A missing value is **NaN, never 0**. A 0 V reading looks like a dead battery and causes false alarms.
- Rows are sorted by time. Duplicate or backwards timestamps are noted in `meta.warnings`.
- Every **Event** has: `type`, `start_s`, `end_s`, `duration_s`, `severity` (low / medium / high), `lat_deg`, `lon_deg`, `flight_mode`, and `details` (a dictionary of detector-specific values). It also carries `evidence` (each comparison that got it flagged: measured value, limit, setting name, and the log reading with its raw timestamp) and `severity_reasons`.
- Every **report** also carries `requested_by` (the signed-in user's email, or "local run" from the command line) and `app_name` (from `config.toml`, placeholder `[App name]`).

### 2.2 Field mapping (checked in M1)

Checked on 2026-12-20 against three public logs in `tests/data/`: ArduPlane 3.8.2-dev (`.bin`), PX4 v1.11.2 on real hardware, and PX4 v1.15.0 in the simulator. **Verified** means the field exists with that name and unit in those logs. Other firmware versions are still *(verify)*.

| Normalized field | ArduPilot `.bin` (message.field) | PX4 `.ulg` (topic.field) |
|---|---|---|
| `gps.fix_type` | `GPS.Status`, 3 = 3D fix. **Verified** | `vehicle_gps_position.fix_type`, 3 = 3D fix. **Verified** (1.11, 1.15) |
| `gps.num_sats` | `GPS.NSats`. **Verified** | `vehicle_gps_position.satellites_used`. **Verified** (1.11, 1.15) |
| `gps.lat_deg` | `GPS.Lat`, already degrees (pymavlink scales it). **Verified** | 1.11: `lat` integer ÷ 1e7. 1.15: renamed `latitude_deg`, float degrees. **Verified**. The rename version is between 1.11 and 1.15 *(verify exact version)*. |
| `gps.lon_deg` | `GPS.Lng`, degrees. **Verified** | 1.11: `lon` ÷ 1e7. 1.15: `longitude_deg`. **Verified** |
| `gps.alt_m` | `GPS.Alt`, metres. **Verified** | 1.11: `alt` integer millimetres ÷ 1000. 1.15: `altitude_msl_m`, metres. **Verified** |
| `battery.voltage_v` | `BAT.Volt`. **Verified** (3.8.2). Several batteries, **verified in source (M3):** up to 4.0 the extra ones are separate messages `BAT2` to `BAT9`; from 4.1 all use `BAT` with a number field, named `Instance` in 4.1 to 4.4 and `Inst` in 4.5 and 4.6. A voltage of 0 is read as missing. | `battery_status.voltage_v`. **Verified**. Two batteries appear as instances 0 and 1. 0 V means "unknown" (**verified in source**, v1.11 to v1.16) and is read as missing, as are rows with `connected` = false. |
| `battery.current_a` | `BAT.Curr`. **Verified**. Without a current sensor, 4.5.7 writes NaN (**verified in source**). | `battery_status.current_a`. **Verified**. The simulator log shows -1.0, which means "unknown" (**verified in source**, v1.11 to v1.16) and is read as missing. |
| `battery.cell_count` | Not logged in `BAT`. **Verified in source** (4.5.7). The user enters it. | `battery_status.cell_count`, the pilot's `BATn_N_CELLS` setting. **Verified** (1.11, 1.15). 0 means "unknown" and is read as missing. |
| `vibration.*` | `VIBE.VibeX`, `VibeY`, `VibeZ`, `Clip0`–`Clip2`. **Verified** (3.8.2). **Verified in source (M4):** from 4.1 there is one row per accelerometer, with its number in `IMU` and a single `Clip`. For older logs the three clip counts are added up. | Not logged directly. `sensor_combined.accelerometer_m_s2[0..2]` **verified**. `vehicle_imu_status.accel_vibration_metric` also exists in both PX4 logs, but measures something else (section 3.3). |
| `modes.mode_name` | `MODE.Mode` is a **number**, not a name. **Verified**. pymavlink decodes it using the vehicle type (plane mode 0 = MANUAL, verified). | `vehicle_status.nav_state`, a number. **Verified**. Names come from PX4's own message definition, **verified** in source for v1.11 to v1.16 (M2). Numbers 7, 8, 9 and 16 were reused for different modes between versions, so they are shown as `nav_state 8` instead of a guessed name. |

### 2.3 How we verified the table (M1)

- **ArduPilot:** `tests/parser/test_mapping.py` runs `mavlogdump.py --types <MSG> --format json` (part of pymavlink) and compares 5 random rows of `GPS`, `BAT`, `VIBE` and `MODE` with our reader.
- **PX4:** the same test runs `ulog2csv` (part of pyulog) and compares 5 random rows of the four detector topics.
- Both tools use the same libraries as our readers, so the check proves our readers pass values through unchanged. It does not prove the logged values are physically correct.
- If a field name differs in a new log, we update this table, not the code guess.
- Some PX4 topics have a first record stamped before the log start (seen in both PX4 logs), so their times show as negative. This is most likely the last value published before logging began *(verify)*.

### 2.4 Cross-check in every report

**Owner decision (2026-12-23).** `parser/cross_check.py` reads the log a second time with pymavlink or pyulog alone and compares every GPS, battery and vibration reading the checks used, plus each reading quoted as evidence for a fault. Values further apart than `cross_check.relative_tolerance`, and missing or extra rows, are mismatches and are shown at the top of the report. If the comparison fails, the report says "not run (error)". It has the same limit as section 2.3: our readers use the same libraries. Flight mode names and computed PX4 vibration are not covered.

## 3. Detectors

Each detector has this signature:
`detect_X(flight: NormalizedFlight, cfg: XConfig) -> DetectorResult`
(`detect_battery_sag` also takes an optional `cell_count`, section 3.2)

Its `cfg` is a dataclass loaded from `config.toml`. **TOML** is a plain-text settings format that allows `#` comments, so every threshold can carry a comment with its source or rationale. Python 3.11+ reads it with the built-in `tomllib` module, so it adds **no new dependency** (chosen over YAML, which would need the PyYAML package). Example:

```toml
[gps_dropout]
min_duration_s = 1.0  # Source: HOW.md 3.1. PX4 EKF2 treats a position source as lost after 1 s without use.
min_sats = 6          # Source: project detection rules. Both firmwares use 6 in their own GPS checks.

[storage]
retention_days = 0    # Owner decision 2026-12-20: keep reports until deleted. 0 = never auto-delete.
```

A `DetectorResult` holds the list of events and a status: **ran**, or **skipped** with a reason (for example, "no BAT messages"). It can also carry **notes** that say which part of a check did not run. A skipped check is never reported as a passed check.

### 3.1 GPS dropout

| Item | Detail |
|---|---|
| **Input fields** | `gps.fix_type` (`GPS.Status` / `vehicle_gps_position.fix_type`), `gps.num_sats`, `gps.lat_deg`, `gps.lon_deg` |
| **Detection rule** | Start an event when `fix_type < min_fix_type` (no 3D fix) **or** `num_sats < min_sats`. End it when both are fine again. Keep events lasting at least `min_duration_s`. Each event records which condition fired (`reason`: `fix_type`, `low_sats`, or both). |
| **Default threshold** | `min_fix_type = 3` · `min_sats = 6` · `min_duration_s = 1.0` |
| **Why this value** | A 3D fix (position from at least four satellites) is what navigation needs. The receiver can report a 3D fix with only 4–5 satellites, but the position is often poor, so the project rules also flag fewer than 6 satellites. **Verified in source (M2):** both firmwares use the same number in their own checks. ArduPilot EKF3 (Copter-4.5.7) fails its pre-flight GPS check below 6 satellites, and PX4 v1.15.0 has `EKF2_REQ_NSATS` = 6 by default and fails its fix check when `fix_type < 3`. Pilots can change these settings. The 1 s minimum matches PX4 v1.15.0, where EKF2 treats a horizontal position source as lost after 1 s without use (`no_aid_timeout_max`). The matching ArduPilot timeout is *(verify)*. |
| **Severity** | low < 2 s · medium 2–10 s · high > 10 s. These are starting bands to tune with real flights. |
| **Output fields** | `start_s`, `end_s`, `duration_s`, `severity`, last good `lat_deg` / `lon_deg` before the dropout, `flight_mode` at start. In `details`: `reason`, `min_num_sats`, `min_fix_type`, `had_good_gps_before` (false = the receiver may still have been starting up), `recovered` (false = the log ended during the dropout) |
| **Known limitations** | GPS messages arrive about every 0.2 s in both real sample logs (0.05 s in the simulator log), so start and end are each accurate to about 0.2 s. **Faults of 1 to 2 s are therefore less reliable:** in 200 random synthetic faults that short, 197 were found and 186 had a duration within 10%. For faults of 2 to 20 s it was 200 of 200 for both. The normal start-up search for satellites is reported as a dropout if it is in the log (the PX4 simulator log shows this). A dropout that flickers is split into several events, and flickers shorter than `min_duration_s` are not reported. If GPS messages stop completely, no event is raised, only a warning about the gap (`parser.gap_warning_s`). PX4 fix type 8 (extrapolated position) counts as good, as it does in PX4's own fix check. ArduPilot describes `NSats` as satellites *visible* and PX4 as satellites *used*, so the same limit may not mean exactly the same thing. The position is the **last known** fix, not the true position. The rule checks only the first GPS receiver. A dropout may not affect flight, if the controller used another sensor. |

### 3.2 Battery sag

| Item | Detail |
|---|---|
| **Input fields** | `battery.voltage_v` (`BAT.Volt` / `battery_status.voltage_v`), `battery.current_a` (`BAT.Curr` / `battery_status.current_a`), `battery.battery_id`. `battery.cell_count` (`battery_status.cell_count`, PX4 only). Extra input: `cell_count`, the manual fallback. |
| **Cell count** | **Owner decision (2026-12-22):** read it from the log when it is there; the user enters it when it is not. PX4 logs it if the pilot set it. ArduPilot does not, so for `.bin` logs it must be entered: one number, or one per battery such as `{1: 6, 2: 12}`. If both are there and disagree, the log's value is used and a note says so. With neither, the detector stops with a clear error. It is an argument, not a value in `config.toml`, because it belongs to the drone and not to the rule. |
| **Per-cell voltage** | `voltage_v ÷ cell_count` |
| **Under load** | `current_a >= min_current_a` |
| **Rule A: low voltage under load** | Event when per-cell voltage < `low_cell_v` under load for at least `min_duration_s`. It ends when the voltage is back or the load stops. |
| **Rule B: sag drop** | Event when per-cell voltage falls by at least `sag_drop_cell_v` within `sag_window_s`, comparing only readings under load, so motors starting from idle do not count. It ends when the voltage is back to less than that drop, or the load stops. |
| **Both rules at once** | Overlapping events on the same battery are reported as one, with `rule` = `both`. |
| **Default thresholds** | `low_cell_v = 3.5` · `critical_cell_v = 3.3` · `min_current_a = 2.0` · `min_duration_s = 2.0` · `sag_drop_cell_v = 0.3` · `sag_window_s = 2.0` · `max_cell_v = 4.4` (cell-count check, not a fault rule) |
| **Why these values** | **Verified in source (M3):** PX4 v1.15.0 describes a "steep dropoff at 3.5V" and treats a cell as empty at 3.6 V by default (`BAT1_V_EMPTY`). **Verified in docs (M3):** ArduPilot's [tuning guide](https://ardupilot.org/copter/docs/setting-up-for-tuning.html) gives 3.3 V per cell as the minimum for standard LiPos. Packs differ, so check the datasheet. **Still our own choices** *(verify)*: 2 A as "under load", 2 s as the minimum time (ArduPilot's own low-battery failsafe waits 10 s by default, verified in Copter-4.5.7), and 0.3 V per cell in 2 s as "too large a drop". For scale, PX4 v1.15.0 expects 0.1 V per cell at full throttle by default and allows 0.07 to 0.5 V (`BAT1_V_LOAD_DROP`). A bench test should settle it. |
| **Severity** | high = per-cell voltage below `critical_cell_v`, by either rule. medium = Rule A. low = Rule B only. |
| **Output fields** | `start_s`, `end_s`, `duration_s`, `severity`, `flight_mode` at start, last known `lat_deg` / `lon_deg`. In `details`: `battery_id`, `cell_count`, `cell_count_source` (`log` or `entered`), `rule` (`low_voltage`, `sag_drop` or `both`), `min_cell_v`, `peak_current_a`, `recovered` (false = the log ended during the sag) |
| **Missing data** | No battery messages: **skipped**. No current data (all readings missing or 0): only Rule A runs, on voltage alone, and the result carries a note. A battery without usable voltage is named in the notes. |
| **Known limitations** | The result is only as good as the **cell count**. The one in a PX4 log is a setting the pilot typed in, so it can be wrong too. We do not guess it from voltage, because a wrong guess gives silent wrong results. A count that is much too small is noticed (more than `max_cell_v` per cell) and that battery is not checked. A count that is slightly wrong is not noticed: 11 instead of 12 looks normal. Voltage always drops under load, so events are flags, not verdicts, and a hard climb can trigger Rule B. In 200 random synthetic sags of 2 to 20 s, all were found with duration within 10%, both at 10 readings per second and at 3.3 (the rates in the ArduPilot and PX4 sample logs). **Sags of 1 to 2 s are often missed:** 104 of 200 were found, because Rule A needs 2 s. One faulty low reading can trigger Rule B, which has no minimum duration. If the voltage never recovers after a sudden drop, that event lasts until the load ends, and a later low-voltage period becomes part of it. A battery that disconnects in flight gives no event, since the readings stop being valid. |

### 3.3 Vibration spike

**Background:** Accelerometers measure acceleration in m/s². Rapid shaking from unbalanced propellers or loose mounts shows up as high readings. **Clipping** means the sensor hit its maximum reading and lost data.

| Item | Detail |
|---|---|
| **Input fields (ArduPilot)** | `VIBE.VibeX`, `VibeY`, `VibeZ` (m/s²) and the clip counts: `Clip0`–`Clip2` up to 4.0, `Clip` from 4.1 (**verified in source**). ArduPilot computes these levels itself: it removes everything slower than 5 Hz, squares the rest, smooths it at 2 Hz and takes the square root (**verified in source**, Copter-4.5.7). |
| **Input fields (PX4)** | PX4 logs no matching level, so we compute one from `sensor_combined.accelerometer_m_s2` (**verified**, 1.11 and 1.15): high-pass filter each axis at `px4_highpass_hz`, then take the RMS over a window of `px4_rms_window_s`. Clipping comes from `sensor_combined.accelerometer_clipping`, one bit per axis (**verified in source**, v1.11.2 to v1.16.0; missing in v1.10.1). `vehicle_imu_status.accel_vibration_metric` is **not** used: PX4 computes it as the smoothed difference between neighbouring readings, which is a different quantity (**verified in source**), and its unit changed from m/s to m/s² between v1.12 and v1.13. |
| **Detection rule** | Event when any axis is at or above `threshold_m_s2` for at least `min_duration_s`, **or** the clip count increases. Flagged periods at most `merge_gap_s` apart, from either rule and any IMU, become one event. |
| **Default thresholds** | `threshold_m_s2 = 30` · `high_m_s2 = 60` · `min_duration_s = 0.5` · `merge_gap_s = 1.0` · PX4 only: `px4_highpass_hz = 5` · `px4_rms_window_s = 0.25` · `px4_min_rate_hz = 100` |
| **Why these values** | **Verified in docs (M4):** ArduPilot's [vibration guide](https://ardupilot.org/copter/docs/common-measuring-vibration.html) says levels below 30 m/s² are normally acceptable, and above 60 m/s² nearly always cause problems with position or altitude hold. 5 Hz is ArduPilot's own filter setting (**verified in source**). **Still our own choices** *(verify)*: 0.5 s, the 1 s merge gap and the 100 Hz minimum. The 0.25 s window was chosen by measuring (M4): the 1 s window planned first gave the right duration for only 157 of 200 synthetic bursts of 2 to 20 s, and 0.25 s gave 200. The 30 and 60 limits were written for ArduPilot; using them for PX4 is not calibrated. |
| **Severity** | medium = 30–60 m/s². high = above 60 m/s² or any clipping. ArduPilot's guide is milder about clipping: under 100 clips in a flight are likely fine. |
| **Output fields** | `start_s`, `end_s`, `duration_s`, `severity`, `flight_mode` at start, last known `lat_deg` / `lon_deg`. In `details`: `rule` (`vibration`, `clipping` or `both`), `peak_m_s2`, `axis`, `imu` (the one with the peak), `clip_count_delta` (PX4: number of readings that clipped), `source` (`logged` or `computed`), `experimental` (true for PX4), `recovered` (false = the log ended during the event) |
| **Missing data** | Neither vibration levels nor accelerometer readings, or readings too far apart (`px4_min_rate_hz`): **skipped**. No clip count, or an IMU whose levels are always 0: a note says what was not checked. Every PX4 result carries a note starting with "EXPERIMENTAL". |
| **Known limitations** | Landing impacts and sudden stick input can look like vibration, so events are **candidates** to review. Results depend on how the sensor is mounted. **ArduPilot:** in 200 random synthetic bursts of 2 to 20 s, all were found with duration within 10%. For 1 to 2 s all 200 were found but only 138 had the right duration, because VIBE fades out over a few tenths of a second and is logged about 10 times a second (Copter-4.5.7, **verified in source**; 25 in the ArduPlane sample). **PX4:** in 200 random synthetic bursts of 2 to 20 s, all were found with duration within 10%. For 1 to 2 s all 200 were found but only 95 had the right duration, because the averaging window blurs the edges. **PX4 can under-read or miss fast shaking:** each logged reading is an average since the one before (**verified in source**), about 5 ms in the real sample. By calculation, that keeps about 64% of shaking at 100 Hz and 30% at 150 Hz. The synthetic bursts do not model this. There is no frequency (FFT) analysis, so the tool cannot identify a propeller imbalance. |

**Severity settings (owner decision 2026-12-23):** the level each finding gives is set in `config.toml` (`severity_*` keys in `[battery_sag]` and `[vibration]`; for GPS the two duration limits). If several findings apply, the worst counts. The defaults are the levels in the tables above.

### 3.4 Report page: fault list, timeline and map (M5)

`fla analyze LOG` runs all checks (`analysis.py`) and writes one HTML file. Each fault has the same number in the list, on the timeline and on the map.

| Part | How it works |
|---|---|
| **Checks table** | One line per check: ran, skipped or error, with the reason and all `notes`. The sentence at the top names every check that did not run. |
| **Fault list** | All events in time order: start, duration, severity, flight mode, last known position, and what happened in words. |
| **Source file** | File name, size, SHA-256 hash (Python's built-in `hashlib`) and the time it was calculated. |
| **Why each fault was flagged** | Rule-based explainability: the `evidence` of each event in words. No machine learning. |
| **Cross-check** | The result of section 2.4, one line per value. |
| **Timeline** | An SVG drawing with one lane per check. Severity is shown by color, bar height and a letter, so it reads in black and white. A check that did not run has a dashed line and says so. The time axis covers the sensor readings, not `duration_s`, because one odd record can stretch the log: the PX4 1.11.2 sample has 6.5 s of sensor data and one record at 1174 s. |
| **Map** | folium draws the flight path, with a break where the 3D fix was lost, and one marker per fault position. Faults within about 1 m share a marker. A position that is missing, impossible or exactly 0, 0 is shown as "unknown" and left off the map. |

**Map background:** the street pictures come from OpenStreetMap. Its server refuses pages opened straight from a file, because browsers then do not say where the request comes from (the "Referer" header; reported by users on the [OpenStreetMap forum](https://community.openstreetmap.org/t/using-osm-tiles-in-a-local-file/143222), read 2026-12-22). Through a web server, also a local one, the header is sent (checked in M5 with Chromium). The other common free source, CARTO, has needed a key since September 2026 ([CARTO docs](https://docs.carto.com/faqs/carto-basemaps)). Loading the pictures tells OpenStreetMap roughly where the drone flew, so `--no-map-background` leaves them out. Whether the pictures load from the hosted app is *(verify in M7)*.

**Known limitations:** the map needs internet, because its JavaScript (Leaflet) is loaded from public servers. The timeline and the list work offline. If GPS messages pause, the path runs straight across the pause. When many faults are close together on the timeline, some number labels are left out; the list has them all.

### 3.5 One-page PDF report (M6)

`fla report LOG` runs the same checks and writes one A4 page with reportlab: source file and SHA-256 hash, the result of each check with its limits from `config.toml`, the faults with severity and reasons, the cross-check in one line, warnings, and limitations. It reuses the fault list and the headline of the HTML report.

- **Always one page.** Everything except the fault list is measured first, and the fault list gets the room that is left. If the faults do not fit, the most severe ones are shown and the page says how many are missing. Long names, notes and warnings are cut and marked.
- **Black and white.** Severity is a word on a shade of grey.
- **Known limitations:** no map or timeline, only coordinates. The built-in fonts cover Western European letters; others are printed as codes.

## 4. Error handling

| Situation | What the code does | What the user sees |
|---|---|---|
| Truncated or corrupt file | Keep all data read before the error. Record a warning with the last good timestamp. | "Partial log: data until 312 s; file ended unexpectedly." |
| Not a flight log | Check file header bytes before parsing: `.ulg` starts with `ULog\x01\x12\x35`, `.bin` with `A3 95 80` (verified in the pyulog and pymavlink sources, M1) | Clear error message, no crash |
| Required message missing (for example no `BAT`) | Detector returns **skipped** with reason | "Battery check skipped: no BAT messages in this log" |
| Unsupported firmware version | Parse best-effort. Mark the version as untested in `meta`. | Warning banner on the report |
| Timestamps go backwards, or large gaps | Sort rows. Record gaps above 1 s as warnings. | Warning list |
| Zero messages for a detector's input | Detector returns skipped | "No GPS data, GPS check not run" |
| Unexpected exception inside one detector | Catch it, log the traceback, run the other detectors | That check shows "error" in the report |
| Upload larger than the size limit | Reject before parsing | "File too large: limit is N MB" (N set in `config.toml`) |
| Parsing fails on the hosted app | Delete the temporary raw file anyway | Readable error, never a raw traceback |
| Database write fails | Still show the report and allow download; nothing half-saved | "Report shown but could not be saved" |

**Golden rule:** A skipped or failed check must never look like a passed check.

## 5. Testing strategy

| Layer | What it tests | Example |
|---|---|---|
| **1. Unit tests on synthetic data** | Each detector rule on hand-made `NormalizedFlight` objects. Fast, many cases. | Inject `fix_type = 1` from t = 60 s to 63 s. Expect 1 event, start 60.0 ± 0.5 s, duration 3.0 ± 0.3 s. |
| **2. Synthetic flights with known faults** | Full pipeline on realistic flights. `tests/synthetic/generate.py` writes faults at the times listed in `faults.json`. | Five GPS faults, three battery sags, two vibration bursts, plus one clean flight that must produce **zero** events. |
| **3. One real sample log per format** | Parser runs on real data. Detectors run without error. Event count matches a hand-checked result. | One ArduPilot `.bin` and one PX4 `.ulg`, from public sample sets *(verify licensing and size before committing them)* |
| **4. Parser mapping tests** | Parsed values match the official tool output (section 2.3) | Compare 5 random rows against `mavlogdump` / `ulog2csv` |
| **5. Storage and privacy tests** | Raw log is never saved; a user only lists their own reports; delete removes a report; only the owner's email opens the admin view; the PDF shows the right "Requested by" email; auto-delete only runs when `retention_days > 0` | After a full upload run, the temp folder is empty and the database has no raw-log column. User A's email never returns user B's reports. Sign-in itself is mocked in tests (no real Google call). With `retention_days = 0`, a 1-year-old report is kept. |
| **6. Integration test** | Full pipeline on a real sample log from `tests/data/` | Upload → parse → detect → PDF → save → list → delete |

**Tolerances:** start time ±0.5 s, duration ±10%.
**Tool:** pytest. Runs locally and in **CI on every push** from M1 onward. **CI (continuous integration)** means a service, here GitHub Actions, that runs the tests automatically each time code is pushed.

**Sample logs:** public logs stored in `tests/data/`, with the source and license of each written in the README.

## 6. Folder structure

```
flight-log-analyzer/
├── README.md              (M8)
├── WHY.md  HOW.md  ROADMAP.md
├── pyproject.toml         dependencies, Python 3.11+
├── Dockerfile             (M8) builds and runs the Streamlit app
├── .github/workflows/
│   └── tests.yml          (M1) CI: runs pytest on every push
├── src/flight_log_analyzer/
│   ├── models.py          NormalizedFlight, Event, DetectorResult dataclasses
│   ├── analysis.py        runs all checks; one crashing does not stop the others
│   ├── provenance.py      SHA-256 hash of the source file
│   ├── config/
│   │   ├── config.toml    thresholds, retention, upload limit (every value has a comment)
│   │   └── loader.py      loads config.toml into dataclasses
│   ├── storage/
│   │   └── reports_db.py  (M7) SQLite: save, list by user email, delete, optional purge
│   ├── parser/
│   │   ├── ardupilot.py   .bin via pymavlink
│   │   └── px4.py         .ulg via pyulog
│   ├── detectors/
│   │   ├── gps_dropout.py
│   │   ├── battery_sag.py
│   │   └── vibration_spike.py
│   ├── report/
│   │   ├── fault_list.py  events in time order, in plain words
│   │   ├── explain.py     why each fault was flagged, in words
│   │   ├── timeline.py    SVG drawing
│   │   ├── map.py         folium
│   │   ├── html.py        everything in one HTML file
│   │   └── pdf.py         reportlab
│   ├── ui/
│   │   ├── app.py         Streamlit upload page and "My reports" (M7)
│   │   └── admin.py       owner-only view of all reports (M7)
│   └── cli.py             command-line entry point
├── tests/
│   ├── unit/
│   ├── parser/            reader tests on the sample logs, incl. the M1 mapping check
│   ├── report/            fault list, timeline, map and page
│   ├── synthetic/         generator script + faults.json (expected answers)
│   └── data/              public sample logs (sources in README), or a download script if too large
└── docs/                  screenshots, demo GIF
```

*Module names follow the project instructions (`parser/`, `detectors/`, `report/`, `ui/`, `config/`, `tests/`), owner decision 2026-12-20. `storage/` is one extra module, needed for the SQLite reports.*

## 7. Storage, retention, and hosting (new in v0.2)

### 7.1 What is saved (SQLite)

**SQLite** is a small database that lives in one file and is built into Python (`sqlite3` module), so it adds no dependency.

| Table `reports` column | Meaning |
|---|---|
| `id` | Random report ID (hard to guess) |
| `user_email` | Google email of the user who requested it (section 7.3). Also printed in the PDF. |
| `created_at` | When the report was made (UTC) |
| `source_format`, `firmware_name`, `firmware_version`, `duration_s` | From `meta` |
| `original_filename` | Name of the uploaded file, for the past-reports list |
| `event_counts` | Number of GPS, battery, and vibration events |
| `events_json` | The fault list: type, time, duration, severity, flight mode, location |
| `pdf` | The PDF report (stored as bytes) |

There is **no column for the raw log**. A test checks this (section 5, layer 5).

### 7.2 Retention

- **Owner decision (2026-12-20): keep reports until they are deleted.** `storage.retention_days = 0` in `config.toml` means no automatic deletion.
- If a value above 0 is set later, expired reports are deleted each time the app starts and each time a new report is saved. (A free tier may not offer scheduled jobs *(verify)*, so we clean up on these events instead of on a timer.)
- The delete button removes one report right away. Users can delete their own reports; the owner can delete any report from the admin view.

### 7.3 Who sees which past reports

**Owner decision (2026-12-20):** each user sees only their own reports; the owner sees all of them.

**Owner decision (2026-12-20, update):** users sign in with their **Google account**. This replaces the earlier private-link plan.

**How sign-in works (plan, to verify in M7):**
- **OpenID Connect (OIDC)** is the standard behind "Sign in with Google": Google checks the user's password and tells our app who they are (email and name). We never see or store passwords.
- Streamlit has built-in sign-in functions for this *(verify exact names and setup in the Streamlit docs for the version we pin)*. They need Streamlit's `auth` extra, which installs **Authlib** and **httpx** (checked on PyPI, 2026-12-20). *(approved by the owner 2026-12-20: Streamlit's `auth` extra, which adds the Authlib and httpx packages, installed in M7, not before)*
- We register the app in Google Cloud Console to get a **client ID** and **client secret**. These are stored as host secrets, never in `config.toml` or the repo.
- After sign-in, every saved report stores the user's email. "My reports" shows only reports with that email.
- The PDF header shows "Requested by: <email>" and "Generated by: [App name]".

**Admin view (owner only):**
- A separate page lists every report with its requesting email, with download and delete.
- It opens only when the signed-in email matches the owner email stored as a host secret *(verify per host)*.
- The privacy note tells users that the owner can access all stored reports.

### 7.4 Hosting

- **Dockerfile:** a recipe that packages Python, the libraries, and the app into a **container** (a self-contained box that runs the same way on any machine). It lets anyone run the app locally with one command, and some free hosts run Docker directly.
- **Free tier options to compare in M8:** Streamlit Community Cloud, Hugging Face Spaces (Docker). Memory, upload size, sleep behavior, and whether files on disk survive a restart are all *(verify)*.
- **Risk:** on many free tiers the disk is **ephemeral** (wiped when the app restarts or redeploys) *(verify per host)*. If so, the SQLite file and past reports would disappear on restart. We document this in the README rather than add paid storage.

## 8. Glossary (for beginners)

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
| **SQLite** | A small database stored in one file, built into Python |
| **Retention period** | How long a saved report is kept before it is deleted automatically (off by default here) |
| **OpenID Connect (OIDC) / OAuth** | The standard way a site lets you "Sign in with Google" without seeing your password |
| **Client ID / client secret** | The app's own ID and password with Google; kept secret on the host |
| **Personal data** | Information that identifies a person, such as an email address |
| **TOML** | A plain-text config format that allows `#` comments; Python 3.11+ reads it with the built-in `tomllib` |
| **Docker / container** | A way to package an app with everything it needs so it runs the same anywhere |
| **CI (continuous integration)** | Automatic test runs on every push, here with GitHub Actions |
| **Free tier** | A hosting plan that costs nothing but limits memory, CPU, and disk |
| **Ephemeral disk** | Storage that is wiped when the app restarts |
