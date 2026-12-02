"""Source-data validity and peak-safe charge limits.

Standalone module without Home Assistant imports so the rules can be
unit-tested in isolation (see tests/test_safety.py).

Two rules live here, both learned the hard way on 2026-11-26:

1. Never act on missing or stale data. An ``unknown`` SOC used to be read
   as 0 %, which started a force charge from the grid that ran for hours.
2. A force charge never outranks the peak guard. It may only use the
   import headroom that the running clock quarter still has.
"""

from __future__ import annotations

import math

_INVALID_STATES = ("unknown", "unavailable", "none", "")


def parse_number(raw) -> float | None:
    """Return a finite float, or None for anything that is not a real value."""
    if raw is None:
        return None
    if isinstance(raw, str) and raw.strip().lower() in _INVALID_STATES:
        return None
    try:
        value = float(raw)
    except (ValueError, TypeError):
        return None
    if math.isnan(value) or math.isinf(value):
        return None
    return value


def data_problems(
    *,
    soc: float | None,
    import_kw: float | None,
    export_kw: float | None,
    inverter_age_s: float | None,
    meter_age_s: float | None,
    inverter_max_age_s: float,
    meter_max_age_s: float,
) -> list[str]:
    """List what makes the source data unfit to act on. Empty list = OK.

    An age of None means "could not be determined" and is not judged:
    an unknown age must never trigger the fail-safe by itself.
    """
    problems: list[str] = []
    if soc is None:
        problems.append("battery SOC unavailable")
    elif not 0 <= soc <= 100:
        problems.append(f"battery SOC out of range ({soc:.0f}%)")
    if import_kw is None:
        problems.append("grid import unavailable")
    if export_kw is None:
        problems.append("grid export unavailable")
    if inverter_age_s is not None and inverter_age_s > inverter_max_age_s:
        problems.append(f"inverter data stale ({inverter_age_s:.0f}s old)")
    if meter_age_s is not None and meter_age_s > meter_max_age_s:
        problems.append(f"meter data stale ({meter_age_s:.0f}s old)")
    return problems


def peak_safe_charge_rate(
    *,
    wanted_w: float,
    import_w: float,
    commanded_w: float,
    budget_w: float,
    peak_threshold_w: float,
    projected_w: float,
    headroom_factor: float = 0.9,
    min_w: int = 200,
    step_w: int = 50,
) -> int:
    """Charge power that keeps the clock quarter under the peak threshold.

    ``import_w`` is the measured grid import, which already contains the
    charge power that is being drawn now (``commanded_w``, 0 when not
    charging). The house load without the battery is the difference.

    The total import is kept at or below ``headroom_factor`` times the
    lower of the peak threshold and the quarter budget (the import the
    rest of the quarter can sustain). Returns 0 when there is no room, or
    when the quarter is already projected above the threshold.
    """
    if projected_w > peak_threshold_w:
        return 0
    house_w = max(0.0, import_w - max(0.0, commanded_w))
    limit_w = headroom_factor * min(budget_w, peak_threshold_w)
    rate = min(float(wanted_w), limit_w - house_w)
    if rate < min_w:
        return 0
    return int(rate // step_w) * step_w
