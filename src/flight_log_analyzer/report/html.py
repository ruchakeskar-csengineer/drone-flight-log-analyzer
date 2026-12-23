"""Put the summary, timeline, fault list and map into one HTML file."""

from __future__ import annotations

from collections.abc import Sequence
from html import escape

from ..analysis import FlightAnalysis
from ..models import STATUS_RAN
from .explain import explain_fault, explain_severity
from .fault_list import CHECK_NAMES, FaultRow, fault_rows
from .map import build_map
from .timeline import SEVERITY_COLORS, build_timeline, flight_span

_CSS = """
:root { color-scheme: light; }
body { font: 15px/1.5 system-ui, sans-serif; color: #191919; background: #fff; max-width: 1000px; margin: 24px auto; padding: 0 16px; }
h1 { font-size: 24px; margin: 0 0 4px; overflow-wrap: anywhere; } h2 { font-size: 18px; margin: 28px 0 8px; }
.muted { color: #666; } .scroll { overflow-x: auto; } svg { width: 100%; min-width: 640px; display: block; }
table { border-collapse: collapse; width: 100%; } th, td { text-align: left; vertical-align: top; padding: 6px 10px 6px 0; border-bottom: 1px solid #e7e7e7; }
th { font-weight: 600; } .num { font-variant-numeric: tabular-nums; white-space: nowrap; }
.dot { display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin-right: 6px; }
.group td { background: #f5f5f5; font-weight: 600; }
.hash { font-family: ui-monospace, monospace; overflow-wrap: anywhere; }
.alert { border: 2px solid #dc3c3d; padding: 8px 12px; }
iframe { width: 100%; height: 460px; border: 1px solid #c2c2c2; }
"""


def headline(analysis: FlightAnalysis, rows: Sequence[FaultRow]) -> str:
    """One sentence with the number of faults, and every check that did not run."""
    not_run = [CHECK_NAMES[r.detector] for r in analysis.results if r.status != STATUS_RAN]
    if len(not_run) == len(analysis.results):
        return "No check could run on this log."
    found = f"{len(rows)} fault{'' if len(rows) == 1 else 's'} found" if rows else "No faults found"
    return f"{found}. Not checked: {', '.join(not_run)}." if not_run else f"{found}. All {len(analysis.results)} checks ran."


def _checks_table(analysis: FlightAnalysis) -> str:
    body = []
    for r in analysis.results:
        outcome = f"Ran, {len(r.events)} found" if r.status == STATUS_RAN else f"Not run ({r.status})"
        remarks = "<br>".join(escape(text) for text in (r.reason, *r.notes) if text)
        body.append(f'<tr><td class="num">{CHECK_NAMES[r.detector]}</td><td class="num">{escape(outcome)}</td>'
            f"<td>{remarks}</td></tr>")
    return f"<table><tr><th>Check</th><th>Result</th><th>Notes</th></tr>{''.join(body)}</table>"


def _faults_table(rows: Sequence[FaultRow]) -> str:
    body = "".join(
        f'<tr><td class="num">{r.number}</td><td class="num">{r.event.start_s:.1f} s</td>'
        f'<td class="num">{r.event.duration_s:.1f} s</td><td>{escape(r.check)}</td>'
        f'<td class="num"><span class="dot" style="background:{SEVERITY_COLORS[r.event.severity]}"></span>'
        f"{escape(r.event.severity)}</td><td>{escape(r.event.flight_mode)}</td>"
        f"<td>{escape(r.location)}</td><td>{escape(r.description)}</td></tr>"
        for r in rows
    )
    heads = ("#", "Start", "Duration", "Fault", "Severity", "Flight mode", "Last known position", "What happened")
    return f"<table><tr>{''.join(f'<th>{h}</th>' for h in heads)}</tr>{body}</table>"


def _provenance(analysis: FlightAnalysis) -> str:
    source = analysis.provenance
    if source is None:
        return '<p class="muted">Source file unknown: this flight was not read from a file.</p>'
    return (
        f'<p class="muted">{escape(source.line)}<br>'
        f'{escape(source.algorithm)}: <span class="hash">{escape(source.digest)}</span></p>'
    )


def _reasons_table(analysis: FlightAnalysis, rows: Sequence[FaultRow]) -> str:
    body = []
    for r in rows:
        title = f"{r.number}. {r.check}, {r.event.start_s:.1f} s. {explain_severity(r)}"
        body.append(f'<tr class="group"><td colspan="3">{escape(title)}</td></tr>')
        for reason in explain_fault(r, analysis.flight.meta.source_format):
            cells = (reason.comparison, reason.limit, reason.reading)
            body.append(f"<tr>{''.join(f'<td>{escape(c)}</td>' for c in cells)}</tr>")
    heads = ("Measured value and limit", "Setting in config.toml", "Where in the log")
    return f"<table><tr>{''.join(f'<th>{h}</th>' for h in heads)}</tr>{''.join(body)}</table>"


def _cross_check_section(analysis: FlightAnalysis) -> str:
    check = analysis.cross_check
    if check is None:
        return "<p>Not run: this flight was not read from a file.</p>"
    parts = [f"<p><b>{escape(check.summary)}</b></p>"]
    if check.fields:
        body = "".join(
            f"<tr><td>{escape(f.log_name)}</td><td>{escape(f.field)}</td><td class=\"num\">{f.instance}</td>"
            f'<td class="num">{f.our_rows:,}</td><td class="num">{f.library_rows:,}</td>'
            f'<td class="num">{f.left_out:,}</td><td>{f.mismatches:,} {escape(f.first_mismatch)}</td></tr>'
            for f in check.fields
        )
        heads = ("In the log", "Our name", "No.", "Our rows", "Library rows", "Marked as no reading", "Mismatches")
        parts.append(
            f'<div class="scroll"><table><tr>{"".join(f"<th>{h}</th>" for h in heads)}</tr>{body}</table></div>'
        )
    if check.fault_mismatches:
        parts.append(f"<ul>{''.join(f'<li>{escape(m)}</li>' for m in check.fault_mismatches)}</ul>")
    parts.append(
        '<p class="muted">The log was read a second time with the library alone and compared with the readings the '
        "checks used. This finds mistakes in how we read the log. It cannot find a bug in the library itself, because "
        "we use it too, and it says nothing about whether the detector rules are right: the library does not look for "
        "faults. Flight mode names and vibration levels we compute ourselves (PX4) are not covered. "
        "“Marked as no reading” counts values such as 0 V that mean “unknown”.</p>"
    )
    return "".join(parts)


def _map_section(analysis: FlightAnalysis, rows: Sequence[FaultRow], background: bool) -> str:
    drawn = build_map(analysis.flight, rows, background)
    if drawn is None:
        return "<p>No map: this log has no usable GPS position.</p>"
    missing = [str(r.number) for r in rows if r.location == "unknown"]
    note = "Click a marker for details. The blue line is the flight path, and the white circle is the first known position."
    if missing:
        note += f" Not on the map, because the position is unknown: fault {', '.join(missing)}."
    if background:
        note += (
            " The map needs internet. If the street background is missing, see the README: OpenStreetMap "
            "refuses pages opened straight from a file."
        )
    # The map is a full page of its own, so it goes in a frame inside this file.
    page = escape(drawn.get_root().render(), quote=True)
    return f'<p class="muted">{escape(note)}</p><iframe title="Map of the flight" srcdoc="{page}"></iframe>'


def build_html(analysis: FlightAnalysis, log_name: str, map_background: bool = True) -> str:
    """Return the whole report as one HTML page. ``log_name`` is shown as the title."""
    meta = analysis.flight.meta
    rows = fault_rows(analysis.results)
    span = flight_span(analysis.flight)
    facts = [meta.firmware, meta.hardware or "unknown vehicle"]
    if span is not None:
        facts.append(f"sensor data from {span[0]:.1f} s to {span[1]:.1f} s")
    parts = [
        f"<h1>{escape(log_name)}</h1>",
        f'<p class="muted">{escape(", ".join(facts))}</p>',
        _provenance(analysis),
        f"<p><b>{escape(headline(analysis, rows))}</b></p>",
    ]
    checked = analysis.cross_check
    if checked is not None and (checked.mismatches or checked.status != STATUS_RAN):
        parts.append(f'<p class="alert">{escape(checked.summary)}</p>')
    if meta.warnings:
        items = "".join(f"<li>{escape(w)}</li>" for w in meta.warnings)
        parts.append(f"<h2>Warnings about this log</h2><ul>{items}</ul>")
    parts.append(f'<h2>Checks</h2><div class="scroll">{_checks_table(analysis)}</div>')
    if timeline := build_timeline(analysis, rows):
        parts.append(
            '<h2>Timeline</h2><p class="muted">A label such as 2H is fault number 2 with high severity '
            f'(L low, M medium, H high). The grey line shows where readings exist.</p><div class="scroll">{timeline}</div>'
        )
    if rows:
        parts.append(f'<h2>Fault list</h2><div class="scroll">{_faults_table(rows)}</div>')
        parts.append(
            '<h2>Why each fault was flagged</h2><p class="muted">Every line is a comparison the check made and found '
            "true. If two rules fired, either one was enough. The checks are fixed rules, not machine learning. "
            "µs is the log's own time, in microseconds.</p>"
            f'<div class="scroll">{_reasons_table(analysis, rows)}</div>'
        )
    parts.append(f"<h2>Map</h2>{_map_section(analysis, rows, map_background)}")
    parts.append(f"<h2>Cross-check</h2>{_cross_check_section(analysis)}")
    parts.append('<p class="muted">Faults are flags to review, not verdicts on the cause.</p>')
    return (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>Flight report: {escape(log_name)}</title><style>{_CSS}</style></head><body>{''.join(parts)}</body></html>"
    )
