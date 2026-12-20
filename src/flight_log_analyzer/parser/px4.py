"""Read PX4 ULog (.ulg) logs with pyulog.

pyulog's ``ULog`` class (pyulog/core.py) loads the whole file. ``ulog.data_list``
holds one entry per *topic instance*: a topic can be logged more than once
(for example two batteries give ``battery_status`` instances 0 and 1, called
``multi_id``). Each entry's ``data`` is a dict of column name -> numpy array,
with ``timestamp`` in microseconds since boot.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pyulog import ULog

from .common import FORMAT_PX4, LogSummary, MessageSummary

# Topics the detectors need (ROADMAP M1, HOW.md 2.2).
DETECTOR_TOPICS: tuple[str, ...] = (
    "vehicle_gps_position",
    "battery_status",
    "sensor_combined",
    "vehicle_status",
)


# ULog layout (checked in pyulog/core.py, _read_file_header and _MessageHeader):
# a 16-byte file header, then messages that each start with a 3-byte header
# (uint16 payload size, uint8 message type) followed by the payload.
_ULOG_FILE_HEADER_LEN = 16
_ULOG_MSG_HEADER_LEN = 3


def bytes_missing_at_end(path: Path | str) -> int:
    """Return how many bytes the last message is short by (0 = file ends cleanly).

    pyulog stops quietly when a file is cut in the middle of a message and does
    not set ``file_corruption`` for it, so we walk the message headers ourselves.
    """
    data = Path(path).read_bytes()
    pos = _ULOG_FILE_HEADER_LEN
    while pos + _ULOG_MSG_HEADER_LEN <= len(data):
        msg_size = int.from_bytes(data[pos : pos + 2], "little")
        pos += _ULOG_MSG_HEADER_LEN + msg_size
    if pos == len(data):
        return 0
    if pos > len(data):
        return pos - len(data)
    return _ULOG_MSG_HEADER_LEN - (len(data) - pos)  # 1-2 stray bytes of a header


def _instance_name(topic: str, multi_id: int) -> str:
    return topic if multi_id == 0 else f"{topic}[{multi_id}]"


def _firmware(ulog: ULog) -> str:
    """Format the firmware version from the log's info fields.

    ``ver_sw_release`` packs the version as 0xMMmmPPTT (major, minor, patch, type),
    e.g. 0x010B0200 -> v1.11.2. Byte layout to verify against PX4 docs; the
    M1 samples decode to plausible versions (1.11.2 and 1.15.0).
    """
    info = ulog.msg_info_dict
    name = str(info.get("sys_name", "PX4"))
    release = info.get("ver_sw_release")
    if isinstance(release, int) and release > 0:
        major, minor, patch = (release >> 24) & 0xFF, (release >> 16) & 0xFF, (release >> 8) & 0xFF
        return f"{name} v{major}.{minor}.{patch}"
    git_hash = info.get("ver_sw")
    return f"{name} (git {git_hash})" if git_hash else name


def read_topic(path: Path | str, topic: str, multi_id: int = 0) -> dict[str, Any]:
    """Return one topic instance as a dict of column name -> numpy array.

    Raises:
        KeyError: the topic instance is not in the log.
    """
    ulog = ULog(str(path), [topic])
    return dict(ulog.get_dataset(topic, multi_id).data)


def summarize(path: Path | str, wanted: tuple[str, ...] = DETECTOR_TOPICS) -> LogSummary:
    """Read the log and summarize every topic instance in it.

    A truncated or damaged file is read as far as possible and marked ``partial``.
    """
    ulog = ULog(str(path))
    # Time zero is the log's start. Some topics have a first record stamped
    # before it (seen in both M1 samples, some even stamped 0), most likely the
    # last value published before logging began (to verify). Those show
    # negative times instead of shifting time zero for the whole log.
    start_us = ulog.start_timestamp

    messages: dict[str, MessageSummary] = {}
    last_seen_us = start_us
    for dataset in sorted(ulog.data_list, key=lambda d: (d.name, d.multi_id)):
        stamps = dataset.data["timestamp"]
        count = len(stamps)
        first = (int(stamps[0]) - start_us) / 1e6 if count else None
        last = (int(stamps[-1]) - start_us) / 1e6 if count else None
        if count:
            last_seen_us = max(last_seen_us, int(stamps[-1]))
        name = _instance_name(dataset.name, dataset.multi_id)
        messages[name] = MessageSummary(
            name=name,
            count=count,
            first_t_s=first,
            last_t_s=last,
            fields=tuple(dataset.data.keys()),
        )

    duration_s = (max(ulog.last_timestamp, last_seen_us) - start_us) / 1e6
    warnings: list[str] = []
    missing_bytes = bytes_missing_at_end(path)
    if missing_bytes:
        # Report the last detector-topic record: a few PX4 topics carry odd
        # timestamps (the 1.11.2 sample has one "mission" record at 1174 s
        # even when cut after 3 s), so the overall last timestamp can mislead.
        ends = [
            m.last_t_s
            for m in messages.values()
            if m.name.split("[", 1)[0] in wanted and m.last_t_s is not None
        ]
        data_until = max(ends) if ends else duration_s
        warnings.append(
            f"Partial log: data until {data_until:.1f} s; file ended unexpectedly "
            f"(last message is {missing_bytes} bytes short)."
        )
    if ulog.file_corruption:
        warnings.append("Damaged log: pyulog skipped corrupt data while reading.")
    partial = bool(missing_bytes) or bool(ulog.file_corruption)
    present_topics = {d.name for d in ulog.data_list}
    missing = [t for t in wanted if t not in present_topics]
    for t in missing:
        warnings.append(f"No {t} topic in this log.")

    hardware = ulog.msg_info_dict.get("ver_hw")
    return LogSummary(
        path=Path(path),
        source_format=FORMAT_PX4,
        firmware=_firmware(ulog),
        hardware=str(hardware) if hardware else None,
        duration_s=duration_s,
        messages=messages,
        missing=missing,
        partial=partial,
        warnings=warnings,
    )
