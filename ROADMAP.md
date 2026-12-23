# ROADMAP: Drone Flight-Log Analyzer

**Status:** Draft v0.2, waiting for review | **Date:** 2026-12-20

**What changed in v0.2:** the MVP is now **hosted for public users** on a free tier, with SQLite storage of reports (never raw logs), Google sign-in, per-user report lists with an owner admin view, personalized PDFs, a TOML config, CI from M1, and a Dockerfile in M8. Dockerfile and CI moved out of the stretch goals. Milestone numbers M1 to M8 are unchanged; M7 and M8 grew. Changed items are marked **(v0.2)**.

**MVP target:** about 5 weeks, which is 25 working days. This assumes a focused full day per working day. If you can give about 2–3 hours per day, plan on roughly double the calendar time.

Each milestone is done only when **every item in its "Done when" list is checked**.

---

## MVP milestones

### M1: Parse one `.bin` and one `.ulg` (3 days)

Goal: print the messages the detectors need, from one real log of each format.

**Done when:**
- [x] `fla dump sample.bin` prints the `GPS`, `BAT`, `VIBE`, and `MODE` messages with counts and time range
- [x] `fla dump sample.ulg` prints `vehicle_gps_position`, `battery_status`, `sensor_combined`, and `vehicle_status`
- [x] The field mapping table in HOW.md section 2.2 is checked against `mavlogdump` and `ulog2csv` output for 5 random rows per log, and every *(verify)* mark is resolved or noted
- [x] A truncated file gives a clear "partial log" warning, not a traceback (one test)
- [x] A non-log file gives a clear error (one test)
- [x] One public sample log per format is stored in `tests/data/`, with its source and license noted for the README **(v0.2)**
- [x] `config/config.toml` exists and loads into dataclasses (built-in `tomllib`); every value has a source or rationale comment **(v0.2)**
- [x] CI (GitHub Actions) runs `pytest` on every push and passes **(v0.2)**
- [x] `pytest` passes for the parser tests

### M2: GPS dropout detector with tests (2 days)

**Done when:**
- [x] Detector follows the rule and defaults in HOW.md section 3.1, including the satellite rule (`num_sats < min_sats`, default 6) **(v0.2)**
- [x] Unit tests cover a fix-type dropout, a low-satellite dropout, and both at once
- [x] All GPS unit tests from HOW.md section 5 pass
- [x] At least 95% of injected GPS faults in the synthetic set are found, with timing within tolerance (±0.5 s start, ±10% duration). Result: 200 of 200 for faults of 2 to 20 s. Faults of 1 to 2 s: 197 of 200 found, 186 within the duration tolerance (HOW.md 3.1)
- [x] A clean synthetic flight gives zero GPS events
- [x] Runs without error on both real sample logs
- [x] Each event has every output field from section 3.1

### M3: Battery sag detector with tests (2 days)

**Done when:**
- [x] Rules A (low voltage under load) and B (sag drop) are implemented and configurable
- [x] The cell count is read from the log when it is there (PX4); otherwise it must be entered, and leaving it out gives a clear error, not a guess (owner decision 2026-12-22, which settles open question 4 below)
- [x] Missing `BAT` data gives a **skipped** status with a reason
- [x] Unit tests cover each severity level
- [x] Injected sags are detected within tolerance; a clean flight gives zero battery events. Result: 200 of 200 for sags of 2 to 20 s. Sags of 1 to 2 s: 104 of 200 found, because Rule A needs 2 s (HOW.md 3.2)
- [x] Note when current data is missing, so only the voltage rule ran. The detector returns the note in `DetectorResult.notes`; printing it is part of the report in M6

### M4: Vibration spike detector with tests (2 days)

**Done when:**
- [x] ArduPilot `VIBE` rule works, including clip counting
- [x] PX4 computed vibration works and is labeled **experimental** in the output
- [x] Injected bursts are detected within tolerance; a clean flight gives zero vibration events. Result: 200 of 200 for bursts of 2 to 20 s, for both formats. Bursts of 1 to 2 s: all found, but only 138 of 200 (ArduPilot) and 95 of 200 (PX4) with the duration within 10% (HOW.md 3.3)
- [x] Threshold sources are written in `config.toml` comments **(v0.2)**
- [x] Both real logs run without error

### M5: Timeline, fault list, and map (3 days)

**Done when:**
- [x] A timeline shows all GPS, battery, and vibration events on one time axis, with one row (lane) per detector
- [x] A fault list (table) shows every event with time, duration, severity, flight mode, and location **(v0.2)**
- [x] A folium map shows each event at its last known position, and clicking a marker shows its details. The map is part of the first version, not a later phase. **(v0.2)**
- [x] The timeline and map are exported as one HTML file: `fla analyze flight.bin`
- [x] Checked by eye on both real logs. Any position that is clearly wrong is a bug. Result: the positions are plausible (ArduPilot sample near Canberra, PX4 sample in Trondheim), but the check was made without the street background, and neither real log contains a fault, so fault markers were only seen on synthetic flights

### M5 additions (owner decision 2026-12-23)

- [x] The report names the source file with its SHA-256 hash
- [x] The severity each finding gives is set in `config.toml`
- [x] Each fault lists why it was flagged: rule, limit, measured value and log timestamp
- [x] The report compares our readings with pymavlink or pyulog. Result: no mismatch on the three sample logs

### M6: One-page PDF report (3 days)

**Done when:**
- [x] One page (A4 or Letter) with: flight summary, event table, thresholds used, skipped or failed checks, and warnings
- [x] Shows the SHA-256 hash and the cross-check result in one line each, and the severity and reasons for each fault. Setting names, log timestamps and the cross-check table stay in the HTML report. If the faults do not fit, the page shows the most severe ones and says how many are missing
- [x] Generated from the CLI: `fla report flight.bin --out report.pdf`
- [x] Reads clearly when printed in black and white. Checked by eye on a greyscale image of the page, not on paper
- [x] Header shows "Requested by" (user email, or "local run" from the CLI) and "Generated by [App name]" **(v0.2)**. The name is still the placeholder
- [ ] One person outside the project reads it and can name the main events within 2 minutes

*Risk:* folium maps are interactive HTML, which PDFs cannot embed. The PDF gives coordinates in the fault table instead, which needs no extra library.

### M7: Hosted-ready web UI, Google sign-in, and report storage (7 days, was 3) **(v0.2)**

**Done when:**
- [ ] The upload page shows a **privacy note** before upload: Google email is stored and printed in the PDF, raw log not stored, reports stored so users can download them again, shown only to the user in the app, the site owner can access all stored reports, users can delete their reports at any time, reports contain GPS locations, run locally for confidential logs (full wording in WHY.md section 6)
- [ ] A user can upload a `.bin` or `.ulg` in the browser and see the fault list, timeline, and map
- [ ] The user can download the PDF
- [ ] The uploaded raw file lives only in a temporary file and is deleted after parsing, even when parsing fails (test)
- [ ] The report and a short summary are saved in SQLite; there is no raw-log column (test)
- [ ] Users sign in with Google (HOW.md 7.3); Authlib and httpx (approved 2026-12-20) are added to the dependencies in this milestone, not before
- [ ] A **My reports** list shows only that user's reports, each with download and **delete** (test: one user never sees another's)
- [ ] An **admin view**, open only to the owner's Google email, lists all reports with their requesting email, with download and delete; the owner email is a host secret (test)
- [ ] With `retention_days = 0` nothing is auto-deleted; with a value above 0, expired reports are removed (test)
- [ ] Both sample logs work end to end (integration test)
- [ ] Errors appear as readable messages, never raw tracebacks
- [ ] Maximum upload size is set in `config.toml` and documented (for example 100 MB; check the free tier's limit in M8)

### M8: Dockerfile, hosting, README, demo GIF (3 days, was 2) **(v0.2)**

**Done when:**
- [ ] A **Dockerfile** builds the app, and `docker run` starts it locally
- [ ] The app is deployed on a free tier and the **live link** works (compare Streamlit Community Cloud and Hugging Face Spaces: memory, upload size, sleep, and whether the disk survives restarts *(verify)*)
- [ ] The README states what happens to stored reports if the host wipes its disk on restart
- [ ] Google client ID and secret and the owner email are set as host secrets; sign-in and the admin view are checked on the live link
- [ ] README has: problem statement, setup in five commands or fewer, a sample report, what each detector checks and does NOT check, sample log sources, privacy and retention policy, known limitations, screenshots. No claim of production readiness.
- [ ] Demo GIF is under 10 MB and shows one full run
- [ ] A LICENSE file is in the repo (license to be chosen)
- [ ] A fresh install on a clean machine or virtual environment works by following the README only

**Total:** 3 + 2 + 2 + 2 + 3 + 3 + 7 + 3 = **25 days (about 5 weeks)**

---

## Risks to watch

| Risk | Early sign | Response |
|---|---|---|
| PX4 vibration does not match ArduPilot | M4 PX4 numbers look unrelated to the injected faults | Keep PX4 vibration experimental; document the difference |
| Field names differ between firmware versions | M1 mapping check fails on a second log | Pin supported firmware versions and list them in the README |
| Real sample logs are too large or have unclear licenses | M1 setup | Use a download script and document the source |
| Scope creep into the stretch goals | Stretch work starts before M8 | Stretch goals wait until after the MVP ships |
| Time estimates are too short | A milestone runs over by 50% | Cut the lowest-priority "Done when" item and record it in the README |
| Free tier wipes the disk on restart **(v0.2)** | Past reports vanish after a redeploy | Document it in the README; do not add paid storage without the owner's approval |
| Free tier is too small for large logs **(v0.2)** | Out-of-memory errors on big uploads | Lower the upload limit in `config.toml`; tell users to run locally |
| Stored reports reveal flight locations and emails **(v0.2)** | A forwarded PDF shows the user's email | Say so in the privacy note; users can delete reports at any time |
| Google sign-in setup is harder than planned **(v0.2)** | M7 sign-in takes over 2 days | Ship M7 with sign-in on the live host only; keep the CLI sign-in-free |

---

## Stretch goals (NOT part of the MVP)

These come after M8. None of them has a date.

- **Side-by-side flight comparison:** two logs on one timeline
- **Editable thresholds in the UI:** change a value and re-run without editing files
- **Isolation Forest anomaly detection:** an unsupervised model from scikit-learn. We would first need to show that it finds something the rules miss *(verify usefulness)*.

---

## Questions for you to decide

Decided on 2026-12-20 (now in the docs): config format TOML; each user sees only their own reports and the owner sees all; reports kept until deleted; satellite rule added (fewer than 6 = dropout); module names `parser/` and `config/`; users sign in with Google and their email is printed in the PDF as "Requested by"; Streamlit's `auth` extra (Authlib, httpx) approved for M7.

Still open:

1. **License:** MIT (simplest), or Apache-2.0 (adds a patent grant)?
2. **Firmware versions:** which ArduPilot and PX4 versions should we support first? I suggest the latest stable release of each, plus one older version to test the "unsupported version" path.
3. **PDF map:** settled in M6: coordinates in the fault table, no map image.
4. **Cell count:** OK for the user to enter it manually for every flight? (My recommendation: yes, for the MVP.) On the hosted app this would be a field on the upload page.
5. **Time budget:** the plan is now about 25 working days. Does that fit your SIH and internship schedule?
6. **App name:** still a placeholder, `[App name]`.
