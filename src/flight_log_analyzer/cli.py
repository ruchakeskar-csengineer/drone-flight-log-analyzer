"""Command-line entry point.

``fla dump LOG`` prints what a log contains. ``fla analyze LOG`` runs the checks
and writes the HTML report. ``fla report LOG`` runs the same checks and writes the
one-page PDF report.

Exit codes: 0 = fine (warnings may still be printed), 1 = partial log, a check stopped
with an error, or the cross-check found a mismatch or could not run, 2 = not a flight log, unreadable, or the report could not be written.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from .analysis import FlightAnalysis, analyze_file
from .config import AppConfig, load_config
from .models import STATUS_ERROR, STATUS_RAN
from .parser import (
    FORMAT_ARDUPILOT,
    FlightLogError,
    LogSummary,
    ardupilot,
    px4,
    summarize_log,
)
from .report import build_html, build_pdf, explain_fault, explain_severity, fault_rows
from .report.fault_list import CHECK_NAMES
from .report.html import headline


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


def parse_cells(text: str) -> int | dict[int, int]:
    """Read ``--cells``: "4" for every battery, or "1=6,2=12" for battery 1 and battery 2."""
    try:
        if "=" not in text:
            cells: int | dict[int, int] = int(text)
            counts = [cells]
        else:
            cells = {int(k): int(v) for k, v in (pair.split("=") for pair in text.split(","))}
            counts = list(cells.values())
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a cell count; use 4, or 1=6,2=12") from None
    if min(counts) < 1:
        raise argparse.ArgumentTypeError("a cell count must be 1 or more")
    return cells


def _run_checks(args: argparse.Namespace, config: AppConfig, out: Path) -> FlightAnalysis | None:
    """Analyze the log and print the findings. Returns None, after printing why, if it could not be read."""
    path = Path(args.log)
    try:
        if out.exists() and path.exists() and out.samefile(path):
            print("Error: --out is the log itself; choose another file name.", file=sys.stderr)
            return None
        analysis = analyze_file(path, config, args.cells)
    except FileNotFoundError:
        print(f"Error: file not found: {path}", file=sys.stderr)
        return None
    except FlightLogError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return None

    flight, source, checked = analysis.flight, analysis.provenance, analysis.cross_check
    rows = fault_rows(analysis.results)
    print(headline(analysis, rows))
    print(f"{source.algorithm}: {source.digest}")
    print(checked.summary)
    for warning in flight.meta.warnings:
        print(f"Warning: {warning}")
    for result in analysis.results:
        if result.status != STATUS_RAN:
            print(f"{CHECK_NAMES[result.detector]} not run ({result.status}): {result.reason}")
        for note in result.notes:
            print(f"{CHECK_NAMES[result.detector]} note: {note}")
    for row in rows:
        event = row.event
        print(
            f"{row.number:>3}. {event.start_s:8.1f} s  {event.duration_s:6.1f} s  {event.severity:<6}  "
            f"{row.check} in {event.flight_mode}. {row.description}"
        )
        for reason in explain_fault(row, flight.meta.source_format):
            print(f"       - {reason.comparison} ({reason.limit})")
        print(f"       - {explain_severity(row)}")
    return analysis


def _write_report(analysis: FlightAnalysis, out: Path, content: bytes) -> int:
    """Write the report and return the exit code."""
    try:
        out.write_bytes(content)
    except OSError as exc:
        print(f"Error: could not write {out}: {exc.strerror}", file=sys.stderr)
        return 2
    print(f"Report written to {out}")
    checked = analysis.cross_check
    failed = any(result.status == STATUS_ERROR for result in analysis.results)
    unverified = checked.status == STATUS_ERROR or checked.mismatches > 0
    return 1 if analysis.flight.meta.partial or failed or unverified else 0


def _cmd_analyze(args: argparse.Namespace) -> int:
    path = Path(args.log)
    out = Path(args.out) if args.out else Path(f"{path.stem}_report.html")
    analysis = _run_checks(args, load_config(), out)
    if analysis is None:
        return 2
    page = build_html(analysis, path.name, map_background=not args.no_map_background)
    return _write_report(analysis, out, page.encode("utf-8"))


def _cmd_report(args: argparse.Namespace) -> int:
    path = Path(args.log)
    out = Path(args.out) if args.out else Path(f"{path.stem}_report.pdf")
    config = load_config()
    analysis = _run_checks(args, config, out)
    if analysis is None:
        return 2
    return _write_report(analysis, out, build_pdf(analysis, config, path.name))


def _add_log_options(command: argparse.ArgumentParser, suffix: str) -> None:
    command.add_argument("log", help="path to an ArduPilot .bin or PX4 .ulg file")
    command.add_argument("--out", help=f"report file to write (default: LOGNAME_report.{suffix} in the current folder)")
    command.add_argument(
        "--cells",
        type=parse_cells,
        help="battery cells in series, needed for ArduPilot logs: 4, or 1=6,2=12 for two batteries",
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Parse command-line arguments and run the chosen command."""
    parser = argparse.ArgumentParser(prog="fla", description="Drone flight-log analyzer")
    sub = parser.add_subparsers(dest="command", required=True)
    dump = sub.add_parser("dump", help="print the messages in a .bin or .ulg log")
    dump.add_argument("log", help="path to an ArduPilot .bin or PX4 .ulg file")
    dump.add_argument("--all", action="store_true", help="list every message type, not only the ones detectors use")
    dump.set_defaults(func=_cmd_dump)
    analyze = sub.add_parser("analyze", help="run the checks and write an HTML report")
    _add_log_options(analyze, "html")
    analyze.add_argument(
        "--no-map-background",
        action="store_true",
        help="draw the map without street pictures, so no map server learns where the drone flew",
    )
    analyze.set_defaults(func=_cmd_analyze)
    report = sub.add_parser("report", help="run the checks and write a one-page PDF report")
    _add_log_options(report, "pdf")
    report.set_defaults(func=_cmd_report)
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
