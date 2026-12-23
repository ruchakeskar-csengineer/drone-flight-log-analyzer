"""The one-page PDF report, drawn with reportlab.

The page has a fixed size, but a flight can have any number of faults. So
everything except the fault list is measured first, and the fault list gets the
room that is left. If it does not fit, the most severe faults are shown and the
page says how many are missing.

Severity is shown as a word on a shade of grey, so it reads in black and white.
"""

from __future__ import annotations

import io
from bisect import bisect_right
from collections.abc import Iterable, Sequence
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Flowable, Paragraph, Spacer, Table

from ..analysis import BATTERY, GPS, VIBRATION, FlightAnalysis
from ..config import AppConfig
from ..models import SEVERITY_LEVELS, STATUS_RAN
from ..parser import FORMAT_PX4
from .explain import explain_fault
from .fault_list import CHECK_NAMES, FaultRow, fault_rows
from .html import headline
from .timeline import flight_span

LOCAL_RUN = "local run"

_MARGIN = 12 * mm
_WIDTH = A4[0] - 2 * _MARGIN
_HEIGHT = A4[1] - 2 * _MARGIN

# Long texts are cut so that one odd log cannot push the rest off the page.
_MAX_NAME, _MAX_NOTE, _MAX_WARNING, _MAX_WARNINGS = 120, 400, 180, 4
_CUT = "… (cut)"

_BODY = ParagraphStyle("body", fontName="Helvetica", fontSize=8, leading=10)
_SMALL = ParagraphStyle("small", parent=_BODY, fontSize=7, leading=8.6)
_TITLE = ParagraphStyle("title", parent=_BODY, fontName="Helvetica-Bold", fontSize=14, leading=17)
_HEADING = ParagraphStyle("heading", parent=_BODY, fontName="Helvetica-Bold", fontSize=9.5, leading=12, spaceBefore=6)
_RESULT = ParagraphStyle("result", parent=_BODY, fontName="Helvetica-Bold", fontSize=10.5, leading=13)
_ALERT = ParagraphStyle("alert", parent=_BODY, fontName="Helvetica-Bold", borderWidth=1.2, borderColor=colors.black, borderPadding=3)

_RULE = colors.HexColor("#999999")
_SEVERITY_FILL = {"low": colors.white, "medium": colors.HexColor("#c8c8c8"), "high": colors.HexColor("#303030")}
_SEVERITY_TEXT = {"low": "#000000", "medium": "#000000", "high": "#ffffff"}

_LIMITATIONS = {
    GPS: "Does not check position jumps, spoofing, accuracy (HDOP) or a second receiver. A normal start-up search "
    "can be listed as a dropout. Faults of 1 to 2 s can be missed or measured wrongly.",
    BATTERY: "Cannot tell whether the cell count is right. Does not check single cells, remaining capacity, battery "
    "health or temperature. Many sags of 1 to 2 s are missed, and a hard climb can look like a sudden drop.",
    VIBRATION: "Does not find the cause or the frequency, and a hard landing can look the same. The measured length "
    "of bursts of 1 to 2 s is unreliable.",
}
_PX4_VIBRATION = (
    " Experimental for PX4: the limits come from ArduPilot's guide, and fast shaking (about 100 Hz and up) can be missed."
)
_GENERAL_LIMITATION = (
    "The checks were tested on faults we injected, not yet on a real flight with faults. "
    "Faults are flags to review, not verdicts on the cause. A check that did not run is not a pass."
)


def _clean(text: str, limit: int = _MAX_NOTE) -> str:
    """Make text from a log or file name safe to print.

    The built-in PDF fonts only cover Western European letters. Anything else is written
    as its code (such as \\u0939), because a wrong or empty box would hide that it is there.
    """
    shown = "".join(
        c if c.isprintable() and c.encode("cp1252", "ignore") else c.encode("unicode_escape").decode("ascii")
        for c in text
    )
    return escape(shown if len(shown) <= limit else shown[:limit] + _CUT)


def _limits(cfg: AppConfig, px4: bool) -> dict[str, str]:
    """The limits each check used, in words. Every number comes from config.toml."""
    gps, battery, vibration = cfg.gps_dropout, cfg.battery_sag, cfg.vibration
    vibration_text = (
        f"At least {vibration.threshold_m_s2:g} m/s² for at least {vibration.min_duration_s:g} s, or any clipping. "
        f"Periods up to {vibration.merge_gap_s:g} s apart count as one. "
        f"Severity: {vibration.severity_vibration}; above {vibration.high_m_s2:g} m/s² {vibration.severity_strong}; "
        f"clipping {vibration.severity_clipping}."
    )
    if px4:
        vibration_text += (
            f" Computed with a {vibration.px4_highpass_hz:g} Hz high-pass filter over {vibration.px4_rms_window_s:g} s; "
            f"needs {vibration.px4_min_rate_hz:g} readings per second."
        )
    return {
        GPS: f"Fix type below {gps.min_fix_type} or fewer than {gps.min_sats} satellites, for at least "
        f"{gps.min_duration_s:g} s. Severity: medium from {gps.severity_medium_s:g} s, high above "
        f"{gps.severity_high_s:g} s, otherwise low.",
        BATTERY: f"Under load ({battery.min_current_a:g} A or more), per cell: below {battery.low_cell_v:g} V for at "
        f"least {battery.min_duration_s:g} s, or a drop of {battery.sag_drop_cell_v:g} V or more within "
        f"{battery.sag_window_s:g} s. Severity: below {battery.critical_cell_v:g} V {battery.severity_critical}; "
        f"low voltage {battery.severity_low_voltage}; drop {battery.severity_sag_drop}. "
        f"Not checked if a cell seems to be above {battery.max_cell_v:g} V.",
        VIBRATION: vibration_text,
    }


def _table(rows: Sequence[Sequence[str | Flowable]], widths: Sequence[float], extra: Iterable[tuple] = ()) -> Table:
    """A plain table with a thin line under each row and a bold first row."""
    cells = [[Paragraph(f"<b>{text}</b>", _SMALL) for text in rows[0]]]
    cells += [[c if isinstance(c, Flowable) else Paragraph(c, _SMALL) for c in row] for row in rows[1:]]
    return Table(
        cells,
        colWidths=[w * _WIDTH for w in widths],
        style=[
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LINEBELOW", (0, 0), (-1, -1), 0.4, _RULE),
            ("LEFTPADDING", (0, 0), (-1, -1), 3),
            ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            ("TOPPADDING", (0, 0), (-1, -1), 1.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
            *extra,
        ],
    )


def _checks_table(analysis: FlightAnalysis, cfg: AppConfig) -> Table:
    limits = _limits(cfg, analysis.flight.meta.source_format == FORMAT_PX4)
    rows: list[list[str]] = [["Check", "Result", "Limits used (config.toml)"]]
    shaded = []
    for number, r in enumerate(analysis.results, start=1):
        if r.status == STATUS_RAN:
            outcome = f"Ran, {len(r.events)} found."
        else:
            outcome = f"<b>NOT RUN ({escape(r.status)}).</b>"
            shaded.append(("BACKGROUND", (0, number), (-1, number), colors.HexColor("#e6e6e6")))
        remarks = " ".join(text for text in (r.reason, *r.notes) if text)
        rows.append([f"<b>{CHECK_NAMES[r.detector]}</b>", f"{outcome} {_clean(remarks)}", limits[r.detector]])
    return _table(rows, (0.12, 0.34, 0.54), shaded)


def _faults_table(rows: Sequence[FaultRow], source_format: str) -> Table:
    heads = ["#", "Start", "Length", "Fault", "Severity", "Flight mode", "Last known position", "What happened and why"]
    body: list[list[str]] = [heads]
    fills = []
    for line, r in enumerate(rows, start=1):
        event = r.event
        # Two rules can share a comparison, such as "under load"; once is enough here.
        why = "; ".join(dict.fromkeys(reason.comparison for reason in explain_fault(r, source_format)))
        severity = " and ".join(reason.text for reason in event.severity_reasons)
        text = _clean(r.description)
        if why:
            text += f"<br/><b>Flagged:</b> {_clean(why)}."
        if severity:
            text += f" <b>Severity:</b> {_clean(severity)}."
        color = _SEVERITY_TEXT[event.severity]
        body.append([
            str(r.number), f"{event.start_s:.1f} s", f"{event.duration_s:.1f} s", r.check,
            f'<font color="{color}"><b>{event.severity.upper()}</b></font>',
            _clean(event.flight_mode, 40), r.location.replace(", ", ",<br/>"), text,
        ])  # fmt: skip
        fills.append(("BACKGROUND", (4, line), (4, line), _SEVERITY_FILL[event.severity]))
    return _table(body, (0.03, 0.065, 0.06, 0.09, 0.08, 0.115, 0.095, 0.465), fills)


def _height(flowables: Iterable[Flowable]) -> float:
    """Room the flowables need, drawn one below the other."""
    return sum(f.wrap(_WIDTH, _HEIGHT)[1] + f.getSpaceBefore() for f in flowables)


def _fault_section(rows: Sequence[FaultRow], source_format: str, room: float) -> list[Flowable]:
    """The fault list, cut to ``room``. The most severe faults win; they stay in time order."""
    if not rows:
        return []
    title = Paragraph("Faults", _HEADING)
    by_severity = sorted(rows, key=lambda r: (-SEVERITY_LEVELS.index(r.event.severity), r.number))

    def section(count: int) -> list[Flowable]:
        shown = sorted(by_severity[:count], key=lambda r: r.number)
        parts: list[Flowable] = [title]
        if count < len(rows):
            parts.append(Paragraph(
                f"<b>Only {count} of {len(rows)} faults fit on this page, the most severe ones. "
                f"{len(rows) - count} more are in the HTML report (fla analyze).</b>", _BODY,
            ))  # fmt: skip
        return [*parts, _faults_table(shown, source_format)] if shown else parts

    if _height(section(len(rows))) <= room:
        return section(len(rows))
    fitting = bisect_right(range(1, len(rows)), room, key=lambda count: _height(section(count)))
    return section(fitting)


def _top(analysis: FlightAnalysis, cfg: AppConfig, rows: Sequence[FaultRow], name: str, requested_by: str) -> list[Flowable]:
    meta, source = analysis.flight.meta, analysis.provenance
    facts = [meta.firmware, meta.hardware or "unknown vehicle"]
    if (span := flight_span(analysis.flight)) is not None:
        facts.append(f"sensor data from {span[0]:.1f} s to {span[1]:.1f} s")
    parts: list[Flowable] = [
        Paragraph(f"Flight report: {_clean(name, _MAX_NAME)}", _TITLE),
        Paragraph(
            f"Requested by: {_clean(requested_by, _MAX_NAME)}. Generated by: {_clean(cfg.report.app_name, _MAX_NAME)}.",
            _BODY,
        ),
        Paragraph(f"Flight: {_clean(', '.join(facts))}", _BODY),
    ]
    if source is None:
        parts.append(Paragraph("Source file unknown: this flight was not read from a file.", _BODY))
    else:
        parts.append(Paragraph(_clean(source.line), _BODY))
        parts.append(Paragraph(f'{source.algorithm}: <font name="Courier">{source.digest}</font>', _BODY))
    parts += [Spacer(0, 5), Paragraph(_clean(headline(analysis, rows)), _RESULT)]
    if (check := analysis.cross_check) is not None and (check.mismatches or check.status != STATUS_RAN):
        parts += [Spacer(0, 6), Paragraph(_clean(check.summary), _ALERT), Spacer(0, 3)]
    if meta.warnings:
        shown = [f"• {_clean(w, _MAX_WARNING)}" for w in meta.warnings[:_MAX_WARNINGS]]
        if left := len(meta.warnings) - len(shown):
            shown.append(f"• {left} more in the HTML report (fla analyze).")
        parts += [Paragraph("Warnings about this log", _HEADING), Paragraph("<br/>".join(shown), _BODY)]
    parts += [Paragraph("Checks", _HEADING), _checks_table(analysis, cfg)]
    return parts


def _bottom(analysis: FlightAnalysis) -> list[Flowable]:
    check = analysis.cross_check
    summary = "Cross-check not run: this flight was not read from a file." if check is None else check.summary
    px4 = analysis.flight.meta.source_format == FORMAT_PX4
    lines = [_GENERAL_LIMITATION]
    for detector, text in _LIMITATIONS.items():
        lines.append(f"<b>{CHECK_NAMES[detector]}:</b> {text}{_PX4_VIBRATION if px4 and detector == VIBRATION else ''}")
    return [
        Paragraph("Cross-check", _HEADING),
        Paragraph(_clean(summary), _BODY),
        Paragraph("Limitations", _HEADING),
        Paragraph("<br/>".join(lines), _SMALL),
    ]


def build_pdf(analysis: FlightAnalysis, cfg: AppConfig, log_name: str, requested_by: str = LOCAL_RUN) -> bytes:
    """Return the report as a one-page A4 PDF.

    ``cfg`` must be the settings the analysis was made with, because the page prints the
    limits from it. ``requested_by`` is the signed-in user's email, or "local run".
    """
    rows = fault_rows(analysis.results)
    top, bottom = _top(analysis, cfg, rows, log_name, requested_by), _bottom(analysis)
    room = _HEIGHT - _height(top) - _height(bottom)
    flowables = [*top, *_fault_section(rows, analysis.flight.meta.source_format, room), *bottom]

    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=A4)
    canvas.setTitle(f"Flight report: {log_name}")
    y = A4[1] - _MARGIN
    for flowable in flowables:
        height = flowable.wrapOn(canvas, _WIDTH, _HEIGHT)[1]
        y -= flowable.getSpaceBefore() + height
        flowable.drawOn(canvas, _MARGIN, y)
    canvas.save()
    return buffer.getvalue()
