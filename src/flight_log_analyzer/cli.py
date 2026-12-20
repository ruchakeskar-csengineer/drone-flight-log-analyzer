"""Command-line entry point: ``fla dump LOG`` prints what a log contains.

Exit codes: 0 = read fine (warnings may still be printed), 1 = partial log,
2 = not a flight log or unreadable.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from .parser import (
    FORMAT_ARDUPILOT,
    FlightLogError,
    LogSummary,
    ardupilot,
    px4,
    summarize_log,
)


def _fmt_t(value: float | None) -> str:
    return "-" if value is None else f"{value:9.2f}"


def format_summary(summary: LogSummary, show_all: bool = False) -> str:
    """Turn a LogSummary into the text ``fla dump`` prints.

    By default only the messages the detectors need are listed; ``show_all``
    lists every message type in the log.
    """
    if summary.source_format == FORMAT_ARDUPILOT:
        wanted = ardupilot.DETECTOR_MESSAGES
        label = "ArduPilot DataFlash (.bin)"
    else:
        wanted = px4.DETECTOR_TOPICS
        label = "PX4 ULog (.ulg)"

    lines = [
        f"File:      {summary.path.name}",
        f"Format:    {label}",
        f"Firmware:  {summary.firmware}",
        f"Vehicle/board: {summary.hardware or 'unknown'}",
        f"Duration:  {summary.duration_s:.2f} s (first to last record)",
        "",
        f"{'Message':<28} {'Count':>7} {'First (s)':>10} {'Last (s)':>10}  Fields",
    ]

    def wanted_match(name: str) -> bool:
        base = name.split("[", 1)[0]  # battery_status[1] -> battery_status
        return base in wanted

    names = sorted(summary.messages) if show_all else [n for n in sorted(summary.messages) if wanted_match(n)]
    for name in names:
        m = summary.messages[name]
        shown = [f for f in m.fields if f not in ("timestamp", "TimeUS")]
        field_text = ", ".join(shown[:8]) + (f", ... (+{len(shown) - 8})" if len(shown) > 8 else "")
        lines.append(
            f"{name:<28} {m.count:>7} {_fmt_t(m.first_t_s):>10} {_fmt_t(m.last_t_s):>10}  {field_text}"
        )
    for name in summary.missing:
        lines.append(f"{name:<28} {'MISSING':>7}")

    if summary.warnings:
        lines.append("")
        lines.append("Warnings:")
        lines.extend(f"  - {w}" for w in summary.warnings)
    return "\n".join(lines)


def _cmd_dump(args: argparse.Namespace) -> int:
    path = Path(args.log)
    try:
        summary = summarize_log(path)
    except FileNotFoundError:
        print(f"Error: file not found: {path}", file=sys.stderr)
        return 2
    except FlightLogError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    print(format_summary(summary, show_all=args.all))
    return 1 if summary.partial else 0


def main(argv: Sequence[str] | None = None) -> int:
    """Parse command-line arguments and run the chosen command."""
    parser = argparse.ArgumentParser(prog="fla", description="Drone flight-log analyzer")
    sub = parser.add_subparsers(dest="command", required=True)
    dump = sub.add_parser("dump", help="print the messages in a .bin or .ulg log")
    dump.add_argument("log", help="path to an ArduPilot .bin or PX4 .ulg file")
    dump.add_argument("--all", action="store_true", help="list every message type, not only the ones detectors use")
    dump.set_defaults(func=_cmd_dump)
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
