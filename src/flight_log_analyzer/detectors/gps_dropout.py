"""GPS dropout detector (HOW.md 3.1).

A reading is bad when the fix type is below ``min_fix_type`` (no 3D fix) or
fewer than ``min_sats`` satellites are reported. Bad readings in a row form one
event, which ends at the first good reading. Short events are dropped.
"""

from __future__ import annotations

import math

from ..config import GpsDropoutConfig
from ..models import (
    STATUS_RAN,
    STATUS_SKIPPED,
    DetectorResult,
    Event,
    Evidence,
    GpsSample,
    LoggedValue,
    NormalizedFlight,
    SeverityReason,
)

DETECTOR_NAME = "gps_dropout"

REASON_FIX = "fix_type"
REASON_SATS = "low_sats"
REASON_BOTH = "both"


def _severity(duration_s: float, cfg: GpsDropoutConfig) -> tuple[str, SeverityReason]:
    if duration_s > cfg.severity_high_s:
        text = f"it lasted {duration_s:g} s, more than {cfg.severity_high_s:g} s"
        return "high", SeverityReason(text, ("gps_dropout.severity_high_s",))
    if duration_s >= cfg.severity_medium_s:
        text = f"it lasted {duration_s:g} s, at least {cfg.severity_medium_s:g} s"
        return "medium", SeverityReason(text, ("gps_dropout.severity_medium_s",))
    text = f"it lasted {duration_s:g} s, less than {cfg.severity_medium_s:g} s"
    return "low", SeverityReason(text, ("gps_dropout.severity_medium_s",))


def _evidence(bad: list[GpsSample], end: GpsSample, duration_s: float, cfg: GpsDropoutConfig) -> tuple[Evidence, ...]:
    """The comparisons behind one dropout, each at its worst reading."""
    evidence = []
    for what, name, limit, key in (
        ("GPS fix type", "fix_type", cfg.min_fix_type, "min_fix_type"),
        ("Satellites", "num_sats", cfg.min_sats, "min_sats"),
    ):
        failed = [s for s in bad if getattr(s, name) < limit]
        if failed:
            worst = min(failed, key=lambda s: getattr(s, name))
            value = getattr(worst, name)
            logged = (LoggedValue(f"gps.{name}", worst.t_raw_us, value),)
            evidence.append(Evidence(what, value, "<", limit, f"gps_dropout.{key}", worst.t_s, logged=logged))
    evidence.append(
        Evidence(
            "Duration", duration_s, ">=", cfg.min_duration_s, "gps_dropout.min_duration_s", bad[0].t_s, "s",
            how=f"from the reading at {bad[0].t_s:.3f} s to the one at {end.t_s:.3f} s",
        )
    )  # fmt: skip
    return tuple(evidence)


def _build_event(
    flight: NormalizedFlight,
    bad: list[GpsSample],
    last_good: GpsSample | None,
    recovered_at: GpsSample | None,
    cfg: GpsDropoutConfig,
) -> Event | None:
    """Turn one run of bad readings into an Event, or None if it is too short."""
    start_s = bad[0].t_s
    end_s = recovered_at.t_s if recovered_at is not None else bad[-1].t_s
    # Log times are whole microseconds; rounding removes floating-point noise
    # so that a dropout of exactly min_duration_s is kept.
    duration_s = round(end_s - start_s, 6)
    if duration_s < cfg.min_duration_s:
        return None

    fix_failed = any(s.fix_type < cfg.min_fix_type for s in bad)
    sats_failed = any(s.num_sats < cfg.min_sats for s in bad)
    if fix_failed and sats_failed:
        reason = REASON_BOTH
    else:
        reason = REASON_FIX if fix_failed else REASON_SATS

    sats = [s.num_sats for s in bad if not math.isnan(s.num_sats)]
    severity, severity_reason = _severity(duration_s, cfg)
    fixes = [s.fix_type for s in bad if not math.isnan(s.fix_type)]
    return Event(
        type=DETECTOR_NAME,
        start_s=start_s,
        end_s=end_s,
        duration_s=duration_s,
        severity=severity,
        lat_deg=last_good.lat_deg if last_good is not None else math.nan,
        lon_deg=last_good.lon_deg if last_good is not None else math.nan,
        flight_mode=flight.mode_at(start_s),
        details={
            "reason": reason,
            "min_num_sats": min(sats) if sats else math.nan,
            "min_fix_type": min(fixes) if fixes else math.nan,
            # False = the log had no good reading yet, so this may be the
            # receiver's normal start-up search, not a fault in flight.
            "had_good_gps_before": last_good is not None,
            # False = the log ended first, so the real dropout may be longer.
            "recovered": recovered_at is not None,
        },
        evidence=_evidence(bad, recovered_at or bad[-1], duration_s, cfg),
        severity_reasons=(severity_reason,),
    )


def detect_gps_dropout(flight: NormalizedFlight, cfg: GpsDropoutConfig) -> DetectorResult:
    """Find periods without a 3D fix or with too few satellites.

    Returns a ``skipped`` result with a reason when the log has no usable GPS
    readings, so a check that did not run is never mistaken for a pass.
    """
    if not flight.gps:
        return DetectorResult(DETECTOR_NAME, STATUS_SKIPPED, "No GPS data in this log; GPS check not run.")
    # A NaN never compares as "below", so a reading with one missing value is
    # judged on the other. A reading with neither value says nothing.
    usable = [s for s in flight.gps if not (math.isnan(s.fix_type) and math.isnan(s.num_sats))]
    if not usable:
        return DetectorResult(
            DETECTOR_NAME,
            STATUS_SKIPPED,
            "GPS data has neither fix type nor satellite count; GPS check not run.",
        )

    events: list[Event] = []
    bad: list[GpsSample] = []
    last_good: GpsSample | None = None

    def close(recovered_at: GpsSample | None) -> None:
        event = _build_event(flight, bad, last_good, recovered_at, cfg)
        if event is not None:
            events.append(event)

    for sample in usable:
        if sample.fix_type < cfg.min_fix_type or sample.num_sats < cfg.min_sats:
            bad.append(sample)
            continue
        if bad:
            close(recovered_at=sample)
            bad = []
        last_good = sample
    if bad:
        close(recovered_at=None)
    return DetectorResult(DETECTOR_NAME, STATUS_RAN, events=tuple(events))
