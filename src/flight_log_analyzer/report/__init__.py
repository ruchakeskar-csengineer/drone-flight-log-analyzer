"""Report layer: fault list, timeline and map in one HTML file, and the one-page PDF."""

from .explain import Reason, explain_fault, explain_severity
from .fault_list import FaultRow, fault_rows
from .html import build_html
from .map import build_map
from .pdf import build_pdf
from .timeline import build_timeline

__all__ = [
    "FaultRow",
    "Reason",
    "build_html",
    "build_map",
    "build_pdf",
    "build_timeline",
    "explain_fault",
    "explain_severity",
    "fault_rows",
]
