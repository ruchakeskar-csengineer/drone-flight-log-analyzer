"""The map: flight path and one numbered marker per fault position, made with folium.

folium writes a web page that uses Leaflet, a JavaScript map library. The page
loads Leaflet and the background pictures ("tiles") from the internet.
"""

from __future__ import annotations

from collections.abc import Sequence
from html import escape

import folium

from ..models import FIX_TYPE_3D, NormalizedFlight
from .fault_list import FaultRow, is_usable_position
from .timeline import SEVERITY_COLORS

_SEVERITY_ORDER = ("low", "medium", "high")
# Path points closer than this many decimals of a degree (about 0.1 m) are drawn once.
_PATH_DECIMALS = 6
# Faults this close together (about 1 m) share a marker, or the top one would hide the rest.
_MARKER_DECIMALS = 5
_CLOSEST_ZOOM = 18  # OpenStreetMap has pictures up to zoom 19


def flight_path(flight: NormalizedFlight) -> list[list[tuple[float, float]]]:
    """Positions with a 3D fix, as lines, with a break at each loss of fix.

    A pause in the GPS messages themselves is not a break: the line runs straight across it.
    """
    lines: list[list[tuple[float, float]]] = []
    broken = True
    for sample in flight.gps:
        if not sample.fix_type >= FIX_TYPE_3D or not is_usable_position(sample.lat_deg, sample.lon_deg):
            broken = True
            continue
        point = (round(sample.lat_deg, _PATH_DECIMALS), round(sample.lon_deg, _PATH_DECIMALS))
        if broken:
            lines.append([point])
            broken = False
        elif lines[-1][-1] != point:
            lines[-1].append(point)
    return lines


def _safe(text: str) -> str:
    """Escape text for HTML that folium places inside a JavaScript template string."""
    return escape(text).replace("\\", "&#92;").replace("`", "&#96;").replace("$", "&#36;")


def _popup_html(rows: Sequence[FaultRow]) -> str:
    return "<hr>".join(
        f"<b>{r.number}. {_safe(r.check)} ({_safe(r.event.severity)})</b><br>"
        f"Start {r.event.start_s:.1f} s, lasted {r.event.duration_s:.1f} s<br>"
        f"Flight mode: {_safe(r.event.flight_mode)}<br>"
        f"{_safe(r.description)}<br>Last known position: {_safe(r.location)}"
        for r in rows
    )


def build_map(flight: NormalizedFlight, rows: Sequence[FaultRow], background: bool = True) -> folium.Map | None:
    """Draw the flight path and the faults, or return None if the log has no usable position.

    Faults without a position are not on the map; the fault list shows them as "unknown".
    With ``background=False`` no map pictures are requested, so no map server
    learns where the drone flew.
    """
    lines = flight_path(flight)
    groups: dict[tuple[float, float], list[FaultRow]] = {}
    for row in rows:
        if is_usable_position(row.event.lat_deg, row.event.lon_deg):
            key = (round(row.event.lat_deg, _MARKER_DECIMALS), round(row.event.lon_deg, _MARKER_DECIMALS))
            groups.setdefault(key, []).append(row)
    points = [p for line in lines for p in line] + list(groups)
    if not points:
        return None

    drawn = folium.Map(
        location=points[0], zoom_start=_CLOSEST_ZOOM, tiles="OpenStreetMap" if background else None, control_scale=True
    )
    for line in lines:
        if len(line) > 1:
            folium.PolyLine(line, color="#2a5db0", weight=3).add_to(drawn)
    if lines:
        folium.CircleMarker(
            lines[0][0], radius=6, color="#191919", weight=2, fill=True, fill_color="#ffffff", fill_opacity=1,
            tooltip="First known position",
        ).add_to(drawn)  # fmt: skip
    for grouped in groups.values():
        first = grouped[0]
        worst = max((r.event.severity for r in grouped), key=_SEVERITY_ORDER.index)
        # One or two faults are named; a longer group shows the first and how many more.
        label = ", ".join(str(r.number) for r in grouped) if len(grouped) <= 2 else f"{first.number} +{len(grouped) - 1}"
        icon = folium.DivIcon(
            icon_size=(44, 24),
            icon_anchor=(22, 12),
            html=(
                f'<div style="background:{SEVERITY_COLORS[worst]};color:#191919;border:2px solid #191919;'
                f'border-radius:12px;font:bold 13px/20px sans-serif;text-align:center">{label}</div>'
            ),
        )
        folium.Marker(
            (first.event.lat_deg, first.event.lon_deg), icon=icon, popup=folium.Popup(_popup_html(grouped), max_width=300)
        ).add_to(drawn)
    corners = [[min(p[i] for p in points) for i in (0, 1)], [max(p[i] for p in points) for i in (0, 1)]]
    drawn.fit_bounds(corners, padding=(30, 30), max_zoom=_CLOSEST_ZOOM)
    return drawn
