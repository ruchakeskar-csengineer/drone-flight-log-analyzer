# ROADMAP: Drone Flight-Log Analyzer

**Status:** Draft v0.1, waiting for review | **Date:** 2026-11-01

**MVP target:** about 4 weeks, which is 20 working days. This assumes a focused full day per working day. If you can give about 2–3 hours per day, plan on roughly double the calendar time.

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
- [ ] `pytest` passes for the parser tests

### M2: GPS dropout detector with tests (2 days)

**Done when:**
- [ ] Detector follows the rule and defaults in HOW.md section 3.1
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
- [ ] Threshold sources are written in `config.toml` comments
- [ ] Both real logs run without error

### M5: Timeline and map (3 days)

**Done when:**
- [ ] A timeline shows all GPS, battery, and vibration events on one time axis, with one row (lane) per detector
- [ ] A folium map shows each event at its last known position, and clicking a marker shows its details
- [ ] The timeline and map are exported as one HTML file
- [ ] Checked by eye on both real logs. Any position that is clearly wrong is a bug.

### M6: One-page PDF report (3 days)

**Done when:**
- [ ] One page (A4 or Letter) with: flight summary, event table, thresholds used, skipped or failed checks, and warnings
- [ ] Generated from the CLI: `fla report flight.bin --out report.pdf`
- [ ] Reads clearly when printed in black and white
- [ ] One person outside the project reads it and can name the main events within 2 minutes

*Risk:* folium maps are interactive HTML, which PDFs cannot embed. We will use a static map image or a coordinate table. Decision needed (see the questions at the end).

### M7: Web UI (3 days)

**Done when:**
- [ ] A user can upload a `.bin` or `.ulg` in the browser and see the timeline, map, and event table
- [ ] The user can download the PDF
- [ ] Both sample logs work end to end
- [ ] Errors appear as readable messages, never raw tracebacks
- [ ] Maximum upload size is set and documented (for example 100 MB)

### M8: README, demo GIF, live link (2 days)

**Done when:**
- [ ] README has: what it does, install steps, a 3-command quick start, and screenshots
- [ ] Demo GIF is under 10 MB and shows one full run
- [ ] Live link works (hosting option to confirm, for example Streamlit Community Cloud or Hugging Face Spaces *(verify availability and limits)*)
- [ ] A LICENSE file is in the repo (license to be chosen)
- [ ] A fresh install on a clean machine or virtual environment works by following the README only

**Total:** 3 + 2 + 2 + 2 + 3 + 3 + 3 + 2 = **20 days (about 4 weeks)**

---

## Risks to watch

| Risk | Early sign | Response |
|---|---|---|
| PX4 vibration does not match ArduPilot | M4 PX4 numbers look unrelated to the injected faults | Keep PX4 vibration experimental; document the difference |
| Field names differ between firmware versions | M1 mapping check fails on a second log | Pin supported firmware versions and list them in the README |
| Real sample logs are too large or have unclear licenses | M1 setup | Use a download script and document the source |
| Scope creep into the stretch goals | Stretch work starts before M8 | Stretch goals wait until after the MVP ships |
| Time estimates are too short | A milestone runs over by 50% | Cut the lowest-priority "Done when" item and record it in the README |

---

## Stretch goals (NOT part of the MVP)

These come after M8. None of them has a date.

- **Side-by-side flight comparison:** two logs on one timeline
- **Editable thresholds in the UI:** change a value and re-run without editing files
- **Isolation Forest anomaly detection:** an unsupervised model from scikit-learn. We would first need to show that it finds something the rules miss *(verify usefulness)*.
- **Dockerfile:** one-command run in a container
- **GitHub Actions CI:** run `pytest` on every push

---

## Questions for you to decide

1. **License:** MIT (simplest), or Apache-2.0 (adds a patent grant)?
2. **Firmware versions:** which ArduPilot and PX4 versions should we support first? I suggest the latest stable release of each, plus one older version to test the "unsupported version" path.
3. **PDF map:** a static map image (needs an extra library), or a coordinate table only (simpler)?
4. **Cell count:** OK for the user to enter it manually for every flight? (My recommendation: yes, for the MVP.)
5. **Time budget:** does the 4-week plan fit your SIH and internship schedule, or should we plan for a longer calendar?
