# ROADMAP: Drone Flight-Log Analyzer

**Status:** Draft v0.2, waiting for review | **Date:** 2026-12-20

**What changed in v0.2:** the MVP is now **hosted for public users** on a free tier, with SQLite storage of reports (never raw logs), per-user report lists with an owner admin view, a TOML config, CI from M1, and a Dockerfile in M8. Dockerfile and CI moved out of the stretch goals. Milestone numbers M1 to M8 are unchanged; M7 and M8 grew. Changed items are marked **(v0.2)**.

**MVP target:** about 5 weeks, which is 23 working days. This assumes a focused full day per working day. If you can give about 2–3 hours per day, plan on roughly double the calendar time.

Each milestone is done only when **every item in its "Done when" list is checked**.

---

## MVP milestones

### M1: Parse one `.bin` and one `.ulg` (3 days)

Goal: print the messages the detectors need, from one real log of each format.

**Done when:**
- [ ] `fla dump sample.bin` prints the `GPS`, `BAT`, `VIBE`, and `MODE` messages with counts and time range
- [ ] `fla dump sample.ulg` prints `vehicle_gps_position`, `battery_status`, `sensor_combined`, and `vehicle_status`
- [ ] The field mapping table in HOW.md section 2.2 is checked against `mavlogdump` and `ulog2csv` output for 5 random rows per log, and every *(verify)* mark is resolved or noted
- [ ] A truncated file gives a clear "partial log" warning, not a traceback (one test)
- [ ] A non-log file gives a clear error (one test)
- [ ] One public sample log per format is stored in `tests/data/`, with its source and license noted for the README **(v0.2)**
- [ ] `config/config.toml` exists and loads into dataclasses (built-in `tomllib`); every value has a source or rationale comment **(v0.2)**
- [ ] CI (GitHub Actions) runs `pytest` on every push and passes **(v0.2)**
- [ ] `pytest` passes for the parser tests

### M2: GPS dropout detector with tests (2 days)

**Done when:**
- [ ] Detector follows the rule and defaults in HOW.md section 3.1, including the satellite rule (`num_sats < min_sats`, default 6) **(v0.2)**
- [ ] Unit tests cover a fix-type dropout, a low-satellite dropout, and both at once
- [ ] All GPS unit tests from HOW.md section 5 pass
- [ ] At least 95% of injected GPS faults in the synthetic set are found, with timing within tolerance (±0.5 s start, ±10% duration)
- [ ] A clean synthetic flight gives zero GPS events
- [ ] Runs without error on both real sample logs
- [ ] Each event has every output field from section 3.1

### M3: Battery sag detector with tests (2 days)

**Done when:**
- [ ] Rules A (low voltage under load) and B (sag drop) are implemented and configurable
- [ ] Running without a `cell_count` gives a clear error, not a guess
- [ ] Missing `BAT` data gives a **skipped** status with a reason
- [ ] Unit tests cover each severity level
- [ ] Injected sags are detected within tolerance; a clean flight gives zero battery events
- [ ] Note in the report when current data is missing, so only the voltage rule ran

### M4: Vibration spike detector with tests (2 days)

**Done when:**
- [ ] ArduPilot `VIBE` rule works, including clip counting
- [ ] PX4 computed vibration works and is labeled **experimental** in the output
- [ ] Injected bursts are detected within tolerance; a clean flight gives zero vibration events
- [ ] Threshold sources are written in `config.toml` comments **(v0.2)**
- [ ] Both real logs run without error

### M5: Timeline, fault list, and map (3 days)

**Done when:**
- [ ] A timeline shows all GPS, battery, and vibration events on one time axis, with one row (lane) per detector
- [ ] A fault list (table) shows every event with time, duration, severity, flight mode, and location **(v0.2)**
- [ ] A folium map shows each event at its last known position, and clicking a marker shows its details. The map is part of the first version, not a later phase. **(v0.2)**
- [ ] The timeline and map are exported as one HTML file
- [ ] Checked by eye on both real logs. Any position that is clearly wrong is a bug.

### M6: One-page PDF report (3 days)

**Done when:**
- [ ] One page (A4 or Letter) with: flight summary, event table, thresholds used, skipped or failed checks, and warnings
- [ ] Generated from the CLI: `fla report flight.bin --out report.pdf`
- [ ] Reads clearly when printed in black and white
- [ ] One person outside the project reads it and can name the main events within 2 minutes

*Risk:* folium maps are interactive HTML, which PDFs cannot embed. We will use a static map image or a coordinate table. Decision needed (see the questions at the end).

### M7: Hosted-ready web UI and report storage (5 days, was 3) **(v0.2)**

**Done when:**
- [ ] The upload page shows a **privacy note** before upload: raw log not stored, reports kept until deleted, users can delete their reports at any time, the site owner can see all reports, reports contain GPS locations, run locally for confidential logs
- [ ] A user can upload a `.bin` or `.ulg` in the browser and see the fault list, timeline, and map
- [ ] The user can download the PDF
- [ ] The uploaded raw file lives only in a temporary file and is deleted after parsing, even when parsing fails (test)
- [ ] The report and a short summary are saved in SQLite; there is no raw-log column (test)
- [ ] Each user gets a private token link (HOW.md 7.3) and is told to bookmark it
- [ ] A **My reports** list shows only that user's reports, each with download and **delete** (test: one user never sees another's)
- [ ] A password-protected **admin view** lets the owner list, download, and delete all reports; the password is a host secret, not in the repo (test)
- [ ] With `retention_days = 0` nothing is auto-deleted; with a value above 0, expired reports are removed (test)
- [ ] Both sample logs work end to end (integration test)
- [ ] Errors appear as readable messages, never raw tracebacks
- [ ] Maximum upload size is set in `config.toml` and documented (for example 100 MB; check the free tier's limit in M8)

### M8: Dockerfile, hosting, README, demo GIF (3 days, was 2) **(v0.2)**

**Done when:**
- [ ] A **Dockerfile** builds the app, and `docker run` starts it locally
- [ ] The app is deployed on a free tier and the **live link** works (compare Streamlit Community Cloud and Hugging Face Spaces: memory, upload size, sleep, and whether the disk survives restarts *(verify)*)
- [ ] The README states what happens to stored reports if the host wipes its disk on restart
- [ ] The admin password is set as a secret on the host and the admin view is checked on the live link
- [ ] README has: problem statement, setup in five commands or fewer, a sample report, what each detector checks and does NOT check, sample log sources, privacy and retention policy, known limitations, screenshots. No claim of production readiness.
- [ ] Demo GIF is under 10 MB and shows one full run
- [ ] A LICENSE file is in the repo (license to be chosen)
- [ ] A fresh install on a clean machine or virtual environment works by following the README only

**Total:** 3 + 2 + 2 + 2 + 3 + 3 + 5 + 3 = **23 days (about 5 weeks)**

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
| Stored reports reveal flight locations **(v0.2)** | A user's private link is shared or leaked | Explain on the page that the link is a key; the user can delete reports at any time |

---

## Stretch goals (NOT part of the MVP)

These come after M8. None of them has a date.

- **Side-by-side flight comparison:** two logs on one timeline
- **Editable thresholds in the UI:** change a value and re-run without editing files
- **Isolation Forest anomaly detection:** an unsupervised model from scikit-learn. We would first need to show that it finds something the rules miss *(verify usefulness)*.
- **User accounts:** only if the private-link approach in M7 is not enough
- **Cookie-based user ID:** so users do not need to bookmark a link (needs an extra package)

---

## Questions for you to decide

Decided on 2026-12-20 (now in the docs): config format TOML; each user sees only their own reports and the owner sees all; reports kept until deleted; satellite rule added (fewer than 6 = dropout); module names `parser/` and `config/`.

Still open:

1. **License:** MIT (simplest), or Apache-2.0 (adds a patent grant)?
2. **Firmware versions:** which ArduPilot and PX4 versions should we support first? I suggest the latest stable release of each, plus one older version to test the "unsupported version" path.
3. **PDF map:** a static map image (needs an extra library), or a coordinate table only (simpler)?
4. **Cell count:** OK for the user to enter it manually for every flight? (My recommendation: yes, for the MVP.) On the hosted app this would be a field on the upload page.
5. **Time budget:** the plan is now about 5 weeks. Does that fit your SIH and internship schedule?
