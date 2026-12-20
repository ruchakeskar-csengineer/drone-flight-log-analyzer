"""Shared pytest fixtures: paths to the public sample logs in tests/data/."""

from pathlib import Path

import pytest

DATA_DIR = Path(__file__).parent / "data"


@pytest.fixture
def ardupilot_bin() -> Path:
    """Real ArduPlane 3.8.2-dev log snippet (about 1 s, cut at 64 KiB)."""
    return DATA_DIR / "ardupilot_plane_3.8.2_test.bin"


@pytest.fixture
def px4_ulg() -> Path:
    """Real PX4 v1.11.2 log from a CubeOrange board (about 6.5 s of sensor data)."""
    return DATA_DIR / "px4_1.11.2_sample_log_small.ulg"


@pytest.fixture
def px4_sitl_ulg() -> Path:
    """PX4 v1.15.0 simulator (SITL) log, kept to show newer field names."""
    return DATA_DIR / "px4_1.15.0_sample_px4_events.ulg"


def write_truncated_copy(src: Path, dest: Path, n_bytes: int) -> Path:
    """Copy only the first ``n_bytes`` of ``src`` to ``dest`` (simulates a cut-off file)."""
    dest.write_bytes(src.read_bytes()[:n_bytes])
    return dest
