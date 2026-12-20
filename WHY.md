# WHY: Drone Flight-Log Analyzer

**Status:** Draft v0.2, waiting for review | **Owner:** Rucha Keskar | **Date:** 2026-12-20

**What changed in v0.2:** the tool is now also **hosted online for public users** on a free tier. The hosted app keeps only the generated report and a short summary, never the raw log. Users **sign in with Google**; each user sees only their own reports, can download them again later, and can delete them at any time. Each PDF shows who requested it and the app name. The owner can see all reports through an admin view. See section 3 (point 4), section 4, and the new section 6.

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
4. **Hosted for quick use, local for confidential logs.** Anyone can try it on the public website with no install. The hosted app **does not keep the raw log**: it keeps only the report and a short summary, which the user can delete at any time. Teams with confidential logs can still run the same open-source code on their own machine (or in Docker) and upload nothing.

**Honest overlap:** If a team only uses ArduPilot, Mission Planner or the UAV Log Viewer may already be enough. PX4 Flight Review is also a hosted upload tool, so "hosted" alone is not a difference. We do not aim to beat these tools at interactive exploration. Our bet is automation, cross-firmware reports, no raw-log storage, user-controlled deletion, and the option to run locally. Success criterion S6 (section 5) tests this bet.

## 4. Non-goals (what this project will NOT do)

- **No live telemetry.** It does not connect to a flying drone or ground station.
- **No tuning advice.** It does not recommend PID gains or parameter changes.
- **No log downloading.** It does not pull logs off a drone or sync with it.
- **No root-cause verdicts.** It flags events; engineers decide the cause.
- **No machine learning in the MVP.** Isolation Forest is a stretch goal only.
- **No safety or regulatory certification.** Reports are for engineering review.
- **No other formats in the MVP** (for example `.tlog`, plain-text logs, or DJI logs).
- **No accounts of our own** (no usernames or passwords stored by us). Changed in v0.2: users sign in with their **Google account**, so we never handle passwords. See section 6.
- **No storage of raw logs.** The uploaded `.bin` or `.ulg` file is processed and then discarded. Only the report and a short summary are saved.
- **No paid hosting or external cloud storage** (such as S3) in the MVP. Everything runs on a free hosting tier.

## 5. Success criteria

| # | Criterion | Target | How we measure it |
|---|---|---|---|
| S1 | Parsing works | 100% of logs in our test set (pinned firmware versions) parse without crashing. Corrupt files give a clear error. | Test suite |
| S2 | Faults are found | At least 95% of injected GPS, battery, and vibration faults are detected | Synthetic test set (HOW.md section 5) |
| S3 | Timing is accurate | Start time within ±0.5 s; duration within ±10% of the injected value | Synthetic test set |
| S4 | Few false alarms | 0 events on clean synthetic flights. At most 2 events per 10-minute real flight at default thresholds. | Clean and real sample logs |
| S5 | Fast enough | Report for a 15-minute flight in under 30 s on a laptop | Timed script |
| S6 | Useful to real users | 3 of 5 interviewed engineers say the report saves them time compared with their current process | Short interviews after M6 |
| S7 | Adoption | 5 people outside the project run it on their own logs within 3 months of release | Issue and discussion activity, plus the count of reports created on the hosted app |
| S8 | Privacy promise is kept | 0 raw log files remain on the server after a report is made. A user never sees another user's reports. A deleted report is gone from the database. | Automated tests (HOW.md section 5) |

*Thresholds in S4 and S5 are starting targets. We will adjust them after the first real-log tests. S5 is measured on a laptop; the free hosting tier may be slower (to verify in M8).*

## 6. Hosting and privacy (new in v0.2)

**Hosting** means running the app on a server so anyone can open it from a browser link. We use a **free tier**, which means limited memory, CPU, and disk (exact limits to verify in M8).

**What the hosted app stores:**

| Data | Stored? | For how long |
|---|---|---|
| Raw log file (`.bin` / `.ulg`) | **No.** Read, processed, then deleted. | Only while the report is being made |
| Generated PDF report | Yes | Until the user (or the owner) deletes it |
| Short summary (flight duration, firmware, event counts, event list with time, flight mode and location) | Yes | Same as the report |

**Retention period** = how long a report is kept before automatic deletion. Owner decision: reports are **kept until deleted** by default. The setting still lives in the config file (`retention_days = 0` means "never delete automatically"), so it can be turned on later without code changes.

**Sign-in and personalized reports.** Users sign in with Google (HOW.md section 7.3) *(approved by the owner 2026-12-20: Streamlit's `auth` extra, which adds the Authlib and httpx packages, installed in M7, not before)*. The app stores the user's Google **email address** with each report. Each PDF shows:
- **Requested by:** the user's email, so it reads as their personal report;
- **Generated by:** the app name, still a placeholder: **[App name]**.

**Who sees which reports.** Each user sees only the reports they requested, and can come back later to view or download them again. The owner can see all reports, with the requesting email, through an admin view. The team does not routinely open stored reports, but **the owner does have access**, and the privacy note says so.

**Privacy note on the upload page.** Before uploading, the user sees a short note that says:
- you sign in with Google, and we store your **email address** with your reports;
- your email is **printed in your PDF** as "Requested by", so anyone you forward the PDF to will see it;
- the raw log is not stored;
- your report and summary are stored on our server so you can view or download them again later;
- your reports are shown only to you in the app. The site owner can access all stored reports for running the service but does not routinely read them;
- you can delete your reports at any time;
- the report **contains GPS locations** of the flight, so it can reveal where the drone flew;
- users with confidential logs should run the tool locally instead.

**Honest limits:** this is a portfolio project, not a production service. We make no uptime or security guarantees, and the README will say so.
