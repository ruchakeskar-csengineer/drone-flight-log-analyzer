"""ROADMAP M1: compare our readers with the official tools for 5 random rows per message.

- ArduPilot: `mavlogdump.py --format json` (installed with pymavlink)
- PX4: `ulog2csv` (installed with pyulog)

Both official tools use the same libraries underneath, so this checks that our
readers pass values through unchanged (no wrong field, scaling or row order).
"""

import csv
import json
import math
import random
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from flight_log_analyzer.parser import ardupilot, px4

ROWS_TO_CHECK = 5


def _tool(name: str) -> str:
    """Find a tool installed with pymavlink/pyulog: next to this Python first, then on PATH."""
    beside_python = Path(sys.executable).parent / name
    path = str(beside_python) if beside_python.exists() else shutil.which(name)
    if path is None:
        pytest.fail(f"{name} not found on PATH; it is installed with pymavlink/pyulog")
    return path


def _same(a, b) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        return math.isclose(float(a), float(b), rel_tol=1e-6, abs_tol=1e-9) or (
            math.isnan(float(a)) and math.isnan(float(b))
        )
    return a == b


@pytest.mark.parametrize("msg_type", ardupilot.DETECTOR_MESSAGES)
def test_ardupilot_rows_match_mavlogdump(ardupilot_bin, msg_type):
    out = subprocess.run(
        [sys.executable, _tool("mavlogdump.py"), "--types", msg_type, "--format", "json", str(ardupilot_bin)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    reference = [json.loads(line)["data"] for line in out.splitlines() if line.startswith("{")]
    ours = ardupilot.read_messages(ardupilot_bin, (msg_type,))
    assert len(ours) == len(reference) > 0
    rng = random.Random(msg_type)
    for i in rng.sample(range(len(ours)), min(ROWS_TO_CHECK, len(ours))):
        for field, value in reference[i].items():
            assert _same(ours[i][field], value), f"{msg_type} row {i} field {field}"


PX4_FIELDS = {
    "vehicle_gps_position": ["timestamp", "fix_type", "satellites_used", "lat", "lon", "alt", "hdop"],
    "battery_status": ["timestamp", "voltage_v", "current_a"],
    "sensor_combined": ["timestamp", "accelerometer_m_s2[0]", "accelerometer_m_s2[1]", "accelerometer_m_s2[2]"],
    "vehicle_status": ["timestamp", "nav_state"],
}


@pytest.mark.parametrize("topic", px4.DETECTOR_TOPICS)
def test_px4_rows_match_ulog2csv(tmp_path, px4_ulg, topic):
    subprocess.run(
        [_tool("ulog2csv"), "-m", topic, "-o", str(tmp_path), str(px4_ulg)],
        capture_output=True,
        check=True,
    )
    csv_path = tmp_path / f"{px4_ulg.stem}_{topic}_0.csv"
    with csv_path.open(newline="") as f:
        reference = list(csv.DictReader(f))
    ours = px4.read_topic(px4_ulg, topic)
    assert len(ours["timestamp"]) == len(reference) > 0
    rng = random.Random(topic)
    for i in rng.sample(range(len(reference)), min(ROWS_TO_CHECK, len(reference))):
        for field in PX4_FIELDS[topic]:
            assert _same(float(ours[field][i]), float(reference[i][field])), f"{topic} row {i} field {field}"
