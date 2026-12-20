# WHY: Drone Flight-Log Analyzer

**Status:** Draft v0.1, waiting for review | **Owner:** Rucha Keskar | **Date:** 2026-11-01

Items marked *(verify)* are claims I could not confirm. Check them before we rely on them.

---

## 1. The problem

Every drone flight writes a **flight log**: a long recording of sensor readings and controller decisions, often thousands of messages per minute.

When a flight goes wrong (the drone drifts, crashes, or returns home early), an engineer usually opens the log and scrolls through numbers and graphs by hand to find the cause. This can take hours per flight.

Three problems are easy to miss this way:

| Problem | What it looks like in the log |
|---|---|
| GPS dropout | The GPS fix quality falls for a few seconds, then comes back |
| Battery sag | Battery voltage falls sharply when the motors draw more current |
| Vibration spike | Accelerometers record a burst of strong shaking |

The data is already recorded. The slow part is finding the events.

## 2. Who it is for

| User | Their pain today | How they would use it |
|---|---|---|
| Flight-software engineers at drone companies | Read raw logs after every test flight | Run it on each test flight, then read the one-page report |
| Test and field engineers | Explain incidents to managers | Attach the PDF to an incident report |
| Small teams using PX4 or ArduPilot | No time to build log tooling | Free first-pass check before deeper analysis |
| Students and researchers | Learning from real logs | Explore how each detector works and how its thresholds change results |

Primary target: **drone software teams**, because they read logs most often.

## 3. What makes it different (honest comparison)

Existing tools overlap with this project. Be aware of this before we make claims.

| Tool | What it does well | Limitation for our use case |
|---|---|---|
| **Mission Planner** (ArduPilot ground station, Windows) | Log browser with graphs; interactive | Mainly ArduPilot; mostly manual reading *(verify current analysis features)* |
| **PX4 Flight Review** (hosted web tool for `.ulg` logs) | Good plots for PX4 logs | PX4 only; hosted, so logs must be uploaded *(verify current features)* |
| **ArduPilot UAV Log Viewer** and ArduPilot's `LogAnalyzer` script | Automatic checks on ArduPilot logs *(verify which checks)* | ArduPilot only |
| **pymavlink / MAVExplorer tools** | Raw dumps and scripting | Needs expert knowledge to interpret |

**Where we want to be different** (each must be proven, not assumed):

1. **One tool for both formats.** `.bin` (ArduPilot) and `.ulg` (PX4) produce the same report, which helps teams flying mixed fleets.
2. **A finding list, not just graphs.** Each event has a timestamp, duration, severity, and location, and fits on one PDF page.
3. **Visible, configurable thresholds.** Every report states which thresholds were used.
4. **Offline and open source.** Teams can analyze confidential logs without uploading them to a website.

**Honest overlap:** If a team only uses ArduPilot, Mission Planner or the UAV Log Viewer may already be enough. We do not aim to beat them at interactive exploration. Our bet is automation, cross-firmware reports, and offline use. Success criterion S6 (section 5) tests this bet.

## 4. Non-goals (what this project will NOT do)

- **No live telemetry.** It does not connect to a flying drone or ground station.
- **No tuning advice.** It does not recommend PID gains or parameter changes.
- **No log downloading.** It does not pull logs off a drone or sync with it.
- **No root-cause verdicts.** It flags events; engineers decide the cause.
- **No machine learning in the MVP.** Isolation Forest is a stretch goal only.
- **No safety or regulatory certification.** Reports are for engineering review.
- **No other formats in the MVP** (for example `.tlog`, plain-text logs, or DJI logs).
- **No accounts, cloud storage, or database** in the MVP.

## 5. Success criteria

| # | Criterion | Target | How we measure it |
|---|---|---|---|
| S1 | Parsing works | 100% of logs in our test set (pinned firmware versions) parse without crashing. Corrupt files give a clear error. | Test suite |
| S2 | Faults are found | At least 95% of injected GPS, battery, and vibration faults are detected | Synthetic test set (HOW.md section 5) |
| S3 | Timing is accurate | Start time within ±0.5 s; duration within ±10% of the injected value | Synthetic test set |
| S4 | Few false alarms | 0 events on clean synthetic flights. At most 2 events per 10-minute real flight at default thresholds. | Clean and real sample logs |
| S5 | Fast enough | Report for a 15-minute flight in under 30 s on a laptop | Timed script |
| S6 | Useful to real users | 3 of 5 interviewed engineers say the report saves them time compared with their current process | Short interviews after M6 |
| S7 | Adoption | 5 people outside the project run it on their own logs within 3 months of release | Issue and discussion activity |

*Thresholds in S4 and S5 are starting targets. We will adjust them after the first real-log tests.*
