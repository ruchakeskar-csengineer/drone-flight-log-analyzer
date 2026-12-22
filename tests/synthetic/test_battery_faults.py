"""Battery faults injected at known times must be found with the right timing (ROADMAP M3)."""

import math
import random
from dataclasses import replace

import pytest

from flight_log_analyzer.config import load_config
from flight_log_analyzer.detectors import detect_battery_sag
from flight_log_analyzer.parser import load_flight
from tests.synthetic.generate import (
    BatteryFault,
    battery_rows,
    gps_rows,
    inject_px4_battery_fault,
    load_expected,
    make_battery_flight,
    write_bin,
)

CONFIG = load_config()
START_TOLERANCE_S = 0.5  # HOW.md section 5
DURATION_TOLERANCE = 0.10
ARDUPILOT_HZ = 10.0  # BAT spacing in the ArduPilot sample log is 0.1 s
PX4_HZ = 10 / 3  # battery_status spacing in the real PX4 sample log is 0.3 s


def analyze(path, cell_count=None):
    flight = load_flight(path, CONFIG.parser.gap_warning_s)
    return flight, detect_battery_sag(flight, CONFIG.battery_sag, cell_count)


@pytest.mark.parametrize("battery_field", ["Inst", "Instance", None])
def test_three_sags_through_a_bin_file(tmp_path, battery_field):
    """File -> parser -> detector, for each way ArduPilot has named the battery number."""
    expected = load_expected()
    faults = [
        BatteryFault(f["start_s"], f["duration_s"], f["drop_cell_v"], f["current_a"])
        for f in expected["battery_faults"]
    ]
    duration_s, cells = expected["flight_duration_s"], expected["battery_cells"]
    sagging = battery_rows(duration_s, faults, cells, expected["battery_rate_hz"], battery_id=2)
    healthy = battery_rows(duration_s, cells=6)
    path = write_bin(
        tmp_path / "sags.bin", gps_rows(duration_s, []), modes=((0.0, 5), (100.0, 6)),
        battery=[*healthy, *sagging], battery_field=battery_field,
    )  # fmt: skip

    flight, result = analyze(path, {1: 6, 2: cells})
    assert not any("Battery" in w for w in flight.meta.warnings)
    assert len(result.events) == len(faults)
    for event, want in zip(result.events, expected["battery_faults"]):
        assert event.start_s == pytest.approx(want["start_s"], abs=START_TOLERANCE_S)
        assert event.duration_s == pytest.approx(want["duration_s"], rel=DURATION_TOLERANCE)
        assert event.details["battery_id"] == 2
        assert event.details["rule"] == want["rule"]
        assert event.details["peak_current_a"] == want["current_a"]
        assert event.severity == want["severity"]
        assert event.flight_mode == ("LOITER" if want["start_s"] < 100 else "RTL")
        assert not math.isnan(event.lat_deg)


def test_clean_bin_file_gives_no_events(tmp_path):
    path = write_bin(tmp_path / "clean.bin", gps_rows(180.0, []), battery=battery_rows(180.0))
    _, result = analyze(path, 4)
    assert (result.status, result.events, result.notes) == ("ran", (), ())


def test_bin_file_without_a_current_sensor(tmp_path):
    """ArduPilot 4.5.7 writes NaN current when the monitor cannot measure it."""
    rows = [replace(s, current_a=math.nan) for s in battery_rows(60.0)]
    _, result = analyze(write_bin(tmp_path / "no_current.bin", gps_rows(60.0, []), battery=rows), 4)
    assert (result.status, result.events) == ("ran", ())
    assert "no current data" in result.notes[0]


def test_bin_file_without_battery_messages_is_skipped(tmp_path):
    _, result = analyze(write_bin(tmp_path / "no_battery.bin", gps_rows(30.0, [])), None)
    assert result.status == "skipped"


def test_battery_gap_gives_a_warning(tmp_path):
    rows = [r for r in battery_rows(30.0) if not 10.0 < r.t_s < 15.0]
    flight, _ = analyze(write_bin(tmp_path / "gap.bin", gps_rows(30.0, []), battery=rows), 4)
    assert any(w.startswith("Battery 1: no messages from 10.0 s to 15.0 s") for w in flight.meta.warnings)


def test_fault_injected_into_a_real_px4_log(tmp_path, px4_ulg):
    """Real PX4 1.11.2 recording: battery 1 (6 cells) overwritten with 3.4 V per cell at 20 A."""
    path = tmp_path / "faulty.ulg"
    assert inject_px4_battery_fault(px4_ulg, path, 2.0, 3.0, voltage_v=20.4, current_a=20.0) == 10
    _, result = analyze(path)  # cell counts come from the log
    (event,) = result.events
    assert event.start_s == pytest.approx(2.0, abs=START_TOLERANCE_S)
    assert event.duration_s == pytest.approx(3.0, rel=DURATION_TOLERANCE)
    assert event.details["battery_id"] == 1
    assert (event.details["cell_count"], event.details["cell_count_source"]) == (6, "log")
    assert event.details["min_cell_v"] == pytest.approx(3.4)
    assert (event.severity, event.flight_mode) == ("medium", "MANUAL")


def score_random_sags(rate_hz, shortest_s, longest_s, n_flights=40):
    """Return (injected, found, found with a good duration, extra events, start errors).

    Each 5-minute flight has 5 sags, with 10 mV per cell of noise and 20 ms of jitter.
    Half of the flights use a fresh pack, where a sag is a sudden drop (Rule B, sometimes
    also Rule A). Half use a worn pack near 3.6 V per cell, where small drops trigger Rule A only.
    """
    injected = found = on_time = extra = 0
    start_errors = []
    for seed in range(n_flights):
        rng = random.Random(seed)
        fresh = seed % 2 == 0
        faults = [
            BatteryFault(
                start_s=55.0 * i + rng.uniform(10.0, 25.0),
                duration_s=rng.uniform(shortest_s, longest_s),
                drop_cell_v=rng.uniform(0.35, 0.7) if fresh else rng.uniform(0.15, 0.28),
                current_a=rng.uniform(30.0, 60.0),
            )
            for i in range(5)
        ]
        pack = {"full_cell_v": 4.1, "used_cell_v": 0.2} if fresh else {"full_cell_v": 3.7, "used_cell_v": 0.02}
        rows = battery_rows(300.0, faults, rate_hz=rate_hz, noise_cell_v=0.01, jitter_s=0.02, seed=seed, **pack)
        events = list(detect_battery_sag(make_battery_flight(rows), CONFIG.battery_sag, 4).events)
        for fault in faults:
            injected += 1
            match = next((e for e in events if abs(e.start_s - fault.start_s) <= START_TOLERANCE_S), None)
            if match is None:
                continue
            events.remove(match)
            found += 1
            start_errors.append(abs(match.start_s - fault.start_s))
            on_time += abs(match.duration_s - fault.duration_s) <= DURATION_TOLERANCE * fault.duration_s
        extra += len(events)
    return injected, found, on_time, extra, start_errors


@pytest.mark.parametrize("rate_hz", [ARDUPILOT_HZ, PX4_HZ])
def test_at_least_95_percent_of_random_sags_found_on_time(rate_hz):
    """ROADMAP M3 target, on sags of 2 to 20 s."""
    injected, _, on_time, extra, _ = score_random_sags(rate_hz, 2.0, 20.0)
    assert injected == 200
    assert on_time / injected >= 0.95
    assert extra == 0


def test_short_sags_are_only_seen_by_the_sudden_drop_rule():
    """Rule A needs 2 s, so about half of the 1 to 2 s sags are missed. HOW.md 3.2 lists this."""
    assert score_random_sags(ARDUPILOT_HZ, 1.0, 2.0)[:4] == (200, 104, 104, 0)


def test_random_clean_flights_give_no_events():
    for seed in range(40):
        rows = battery_rows(300.0, noise_cell_v=0.01, jitter_s=0.02, seed=seed)
        assert detect_battery_sag(make_battery_flight(rows), CONFIG.battery_sag, 4).events == ()
