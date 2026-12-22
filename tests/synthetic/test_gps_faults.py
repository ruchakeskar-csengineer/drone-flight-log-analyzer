"""Faults injected at known times must be found with the right timing (ROADMAP M2)."""

import random

import pytest

from flight_log_analyzer.config import load_config
from flight_log_analyzer.detectors import detect_gps_dropout
from flight_log_analyzer.parser import load_flight
from tests.synthetic.generate import (
    GpsFault,
    gps_rows,
    inject_px4_gps_fault,
    load_expected,
    make_flight,
    write_bin,
)

CONFIG = load_config()
START_TOLERANCE_S = 0.5  # HOW.md section 5
DURATION_TOLERANCE = 0.10


def analyze(path):
    flight = load_flight(path, CONFIG.parser.gap_warning_s)
    return flight, detect_gps_dropout(flight, CONFIG.gps_dropout)


def test_five_faults_through_a_bin_file(tmp_path):
    """File -> parser -> detector, compared with the answers in faults.json."""
    expected = load_expected()
    faults = [GpsFault(f["start_s"], f["duration_s"], f["fix_type"], f["num_sats"]) for f in expected["gps_faults"]]
    rows = gps_rows(expected["flight_duration_s"], faults, expected["gps_rate_hz"])
    path = write_bin(tmp_path / "faults.bin", rows, modes=((0.0, 5), (80.0, 6)))

    flight, result = analyze(path)
    assert flight.meta.firmware.startswith("ArduCopter")
    assert len(result.events) == len(faults)
    for event, want in zip(result.events, expected["gps_faults"]):
        assert event.start_s == pytest.approx(want["start_s"], abs=START_TOLERANCE_S)
        assert event.duration_s == pytest.approx(want["duration_s"], rel=DURATION_TOLERANCE)
        assert event.details["reason"] == want["reason"]
        assert event.details["min_num_sats"] == want["num_sats"]
        assert event.severity == want["severity"]
        assert event.flight_mode == ("LOITER" if want["start_s"] < 80 else "RTL")


def test_clean_bin_file_gives_no_events(tmp_path):
    flight, result = analyze(write_bin(tmp_path / "clean.bin", gps_rows(180.0, [])))
    assert (result.status, result.events) == ("ran", ())
    assert not any(w.startswith("GPS:") for w in flight.meta.warnings)


def test_only_the_first_receiver_is_used(tmp_path):
    good, faulty = gps_rows(30.0, []), gps_rows(30.0, [GpsFault(10.0, 5.0)])
    _, second_bad = analyze(write_bin(tmp_path / "second_bad.bin", good, second_receiver=faulty))
    assert second_bad.events == ()
    _, first_bad = analyze(write_bin(tmp_path / "first_bad.bin", faulty, second_receiver=good))
    assert len(first_bad.events) == 1


def test_gps_gap_gives_a_warning(tmp_path):
    rows = [r for r in gps_rows(30.0, []) if not 10.0 < r.t_s < 15.0]
    flight, result = analyze(write_bin(tmp_path / "gap.bin", rows))
    assert result.events == ()  # known limitation: the rule needs readings to judge
    assert any("no messages from 10.0 s to 15.0 s" in w for w in flight.meta.warnings)


def test_log_without_gps_is_skipped(tmp_path):
    _, result = analyze(write_bin(tmp_path / "no_gps.bin", []))
    assert result.status == "skipped"


def test_fault_injected_into_a_real_px4_log(tmp_path, px4_ulg):
    """Real PX4 1.11.2 recording with 2 s of GPS readings overwritten."""
    fault = GpsFault(2.0, 2.0, fix_type=1, num_sats=3)
    path = tmp_path / "faulty.ulg"
    assert inject_px4_gps_fault(px4_ulg, path, fault) == 10  # 2 s at 5 Hz
    _, result = analyze(path)
    (event,) = result.events
    assert event.start_s == pytest.approx(fault.start_s, abs=START_TOLERANCE_S)
    assert event.duration_s == pytest.approx(fault.duration_s, rel=DURATION_TOLERANCE)
    assert event.details["reason"] == "both"
    assert event.flight_mode == "MANUAL"
    assert event.lat_deg == pytest.approx(63.41705, abs=1e-4)


def random_flights(n_flights, shortest_s, longest_s):
    """Yield (faults, flight): 5 random faults per 5-minute flight, 5 Hz with 20 ms jitter."""
    for seed in range(n_flights):
        rng = random.Random(seed)
        faults = [
            GpsFault(
                start_s=60.0 * i + rng.uniform(5.0, 30.0),
                duration_s=rng.uniform(shortest_s, longest_s),
                fix_type=rng.choice([0, 1, 2]) if kind != "sats" else 3,
                num_sats=rng.randint(0, 5) if kind != "fix" else 12,
            )
            for i, kind in enumerate(rng.choice(["fix", "sats", "both"]) for _ in range(5))
        ]
        yield faults, make_flight(faults, 300.0, jitter_s=0.02, seed=seed)


def score_random_faults(shortest_s, longest_s):
    """Return (injected, found, found with a good duration, extra events) over 40 flights."""
    injected = found = on_time = extra = 0
    for faults, flight in random_flights(40, shortest_s, longest_s):
        events = list(detect_gps_dropout(flight, CONFIG.gps_dropout).events)
        for fault in faults:
            injected += 1
            match = next((e for e in events if abs(e.start_s - fault.start_s) <= START_TOLERANCE_S), None)
            if match is None:
                continue
            events.remove(match)
            found += 1
            on_time += abs(match.duration_s - fault.duration_s) <= DURATION_TOLERANCE * fault.duration_s
        extra += len(events)
    return injected, found, on_time, extra


def test_at_least_95_percent_of_random_faults_found_on_time():
    """ROADMAP M2 target, on faults of 2 to 20 s."""
    injected, _, on_time, extra = score_random_faults(2.0, 20.0)
    assert injected == 200
    assert on_time / injected >= 0.95
    assert extra == 0


def test_short_faults_are_found_but_timed_less_well():
    """Faults of 1 to 2 s miss the 95% timing target; HOW.md 3.1 lists this limitation.

    At 5 Hz one reading is 0.2 s, which is more than 10% of a fault this short.
    """
    injected, found, on_time, extra = score_random_faults(1.0, 2.0)
    assert (injected, found, on_time, extra) == (200, 197, 186, 0)


def test_random_clean_flights_give_no_events():
    for seed in range(40):
        flight = make_flight((), 300.0, jitter_s=0.02, seed=seed)
        assert detect_gps_dropout(flight, CONFIG.gps_dropout).events == ()
