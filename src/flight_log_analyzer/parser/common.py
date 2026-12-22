"""Shared types and helpers for both log readers.

A *message* (ArduPilot) or *topic* (PX4) is one kind of record in a log,
for example ``GPS`` or ``vehicle_gps_position``. A summary says, for each
message, how many rows it has, when it starts and ends, and which fields it has.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

# First bytes of each format (checked in the library sources, M1):
# - ULog: pyulog's ULog.HEADER_BYTES = b"ULog\x01\x12\x35"
# - DataFlash .bin: pymavlink DFReader_binary HEAD1=0xA3, HEAD2=0x95, then
#   message id 0x80 (128), the FMT message that every .bin starts with.
ULOG_MAGIC = b"ULog\x01\x12\x35"
DATAFLASH_MAGIC = bytes([0xA3, 0x95, 0x80])

FORMAT_ARDUPILOT = "ardupilot_bin"
FORMAT_PX4 = "px4_ulg"


class FlightLogError(Exception):
    """Base error for a log that cannot be read."""


class NotAFlightLogError(FlightLogError):
    """The file is not an ArduPilot .bin or a PX4 .ulg log."""


@dataclass(frozen=True)
class MessageSummary:
    """Counts and time range for one message type (or one PX4 topic instance).

    Times are seconds since the first timestamped record in the log.
    """

    name: str
    count: int
    first_t_s: float | None
    last_t_s: float | None
    fields: tuple[str, ...]


@dataclass
class LogSummary:
    """What ``fla dump`` prints for one log."""

    path: Path
    source_format: str
    firmware: str
    hardware: str | None
    duration_s: float
    messages: dict[str, MessageSummary]
    missing: list[str]
    log_start_us: int | None = None  # raw time that t_s = 0 stands for
    partial: bool = False
    warnings: list[str] = field(default_factory=list)


def detect_format(path: Path | str) -> str:
    """Return FORMAT_ARDUPILOT or FORMAT_PX4 by reading the file's first bytes.

    The file extension is ignored because users rename files.

    Raises:
        NotAFlightLogError: the header matches neither format.
        FileNotFoundError: the file does not exist.
    """
    with Path(path).open("rb") as f:
        head = f.read(len(ULOG_MAGIC))
    if head.startswith(ULOG_MAGIC):
        return FORMAT_PX4
    if head.startswith(DATAFLASH_MAGIC):
        return FORMAT_ARDUPILOT
    raise NotAFlightLogError(
        f"{Path(path).name} is not a flight log: expected an ArduPilot .bin "
        "(DataFlash) or a PX4 .ulg (ULog) file."
    )
