"""Unit tests for the source-data fail-safe and the peak-safe force charge.

The scenarios are the ones that went wrong on 2026-11-26: an ``unknown``
SOC that was read as 0 %, inverter values that stood still for hours, and
a force charge that pushed the quarter average over the peak threshold.

Expected values are derived by hand, never from the implementation.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

_PATH = Path(__file__).parent.parent / "custom_components" / "sofar_me3000sp" / "safety.py"
_spec = importlib.util.spec_from_file_location("sofar_safety", _PATH)
safety = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(safety)

parse_number = safety.parse_number
data_problems = safety.data_problems
peak_safe_charge_rate = safety.peak_safe_charge_rate

_FRESH = {"inverter_age_s": 20, "meter_age_s": 1, "inverter_max_age_s": 300, "meter_max_age_s": 300}


# --- parse_number -----------------------------------------------------------


def test_parse_number_never_invents_a_zero() -> None:
    for raw in ("unknown", "unavailable", "", "None", None, "abc", "nan", float("inf")):
        assert parse_number(raw) is None, raw


def test_parse_number_keeps_real_values() -> None:
    assert parse_number("0") == 0.0
    assert parse_number("89.0") == 89.0
    assert parse_number(0.718) == 0.718


# --- data_problems ----------------------------------------------------------


def test_healthy_sources_have_no_problems() -> None:
    assert data_problems(soc=89, import_kw=0.7, export_kw=0.0, **_FRESH) == []


def test_zero_is_a_real_value_not_a_problem() -> None:
    assert data_problems(soc=0, import_kw=0.0, export_kw=0.0, **_FRESH) == []


def test_unknown_soc_is_a_problem() -> None:
    """The original incident: SOC unknown must not become 'SOC 0 %'."""
    problems = data_problems(soc=None, import_kw=1.2, export_kw=0.0, **_FRESH)
    assert problems == ["battery SOC unavailable"]


def test_missing_meter_is_a_problem() -> None:
    problems = data_problems(soc=50, import_kw=None, export_kw=None, **_FRESH)
    assert problems == ["grid import unavailable", "grid export unavailable"]


def test_soc_out_of_range_is_a_problem() -> None:
    assert data_problems(soc=255, import_kw=1.0, export_kw=0.0, **_FRESH) == ["battery SOC out of range (255%)"]


def test_frozen_inverter_values_are_stale() -> None:
    """Values that stood still from 14:00 to 16:30 while the battery charged."""
    problems = data_problems(
        soc=19, import_kw=2.6, export_kw=0.0,
        inverter_age_s=9000, meter_age_s=1, inverter_max_age_s=300, meter_max_age_s=300,
    )
    assert problems == ["inverter data stale (9000s old)"]


def test_stale_meter_is_a_problem() -> None:
    problems = data_problems(
        soc=50, import_kw=1.0, export_kw=0.0,
        inverter_age_s=20, meter_age_s=301, inverter_max_age_s=300, meter_max_age_s=300,
    )
    assert problems == ["meter data stale (301s old)"]


def test_unknown_age_is_not_judged() -> None:
    """An age that cannot be determined must not trigger the fail-safe."""
    problems = data_problems(
        soc=50, import_kw=1.0, export_kw=0.0,
        inverter_age_s=None, meter_age_s=None, inverter_max_age_s=300, meter_max_age_s=300,
    )
    assert problems == []


# --- peak_safe_charge_rate --------------------------------------------------

_Q = {"budget_w": 99999, "peak_threshold_w": 3000, "projected_w": 1250}


def test_full_rate_when_there_is_room() -> None:
    """House 1000 W, limit 0.9 x 3000 = 2700 W → room 1700 W ≥ wanted 1500 W."""
    assert peak_safe_charge_rate(wanted_w=1500, import_w=1000, commanded_w=0, **_Q) == 1500


def test_rate_is_limited_by_house_load() -> None:
    """The afternoon of the incident: house 1250 W → 2700 − 1250 = 1450 W."""
    assert peak_safe_charge_rate(wanted_w=1500, import_w=1250, commanded_w=0, **_Q) == 1450


def test_own_charge_power_is_not_counted_as_house_load() -> None:
    """Import 2700 W of which 1450 W is the charge itself → house still 1250 W."""
    assert peak_safe_charge_rate(wanted_w=1500, import_w=2700, commanded_w=1450, **_Q) == 1450


def test_rate_drops_when_the_house_load_rises() -> None:
    """Oven on: house 2200 W → 2700 − 2200 = 500 W."""
    assert peak_safe_charge_rate(wanted_w=1500, import_w=2200 + 1450, commanded_w=1450, **_Q) == 500


def test_pause_when_room_is_below_the_minimum() -> None:
    """House 2600 W → room 100 W < 200 W minimum → pause."""
    assert peak_safe_charge_rate(wanted_w=1500, import_w=2600, commanded_w=0, **_Q) == 0


def test_pause_when_house_alone_exceeds_the_limit() -> None:
    assert peak_safe_charge_rate(wanted_w=1500, import_w=4800, commanded_w=0, **_Q) == 0


def test_pause_when_quarter_is_already_projected_over() -> None:
    assert peak_safe_charge_rate(
        wanted_w=1500, import_w=500, commanded_w=0, budget_w=99999, peak_threshold_w=3000, projected_w=3100,
    ) == 0


def test_tight_quarter_budget_limits_the_rate() -> None:
    """Budget 2000 W left for the quarter → limit 1800 W, house 1000 W → 800 W."""
    assert peak_safe_charge_rate(
        wanted_w=1500, import_w=1000, commanded_w=0, budget_w=2000, peak_threshold_w=3000, projected_w=2500,
    ) == 800


def test_rate_is_rounded_down_to_the_step() -> None:
    """Room 2700 − 1273 = 1427 W → 1400 W on a 50 W step, never rounded up."""
    assert peak_safe_charge_rate(wanted_w=1500, import_w=1273, commanded_w=0, **_Q) == 1400


def test_total_import_never_exceeds_the_limit() -> None:
    """For any house load the resulting total stays at or below 2700 W."""
    for house in range(0, 5000, 37):
        rate = peak_safe_charge_rate(wanted_w=3000, import_w=house, commanded_w=0, **_Q)
        assert rate == 0 or house + rate <= 2700, (house, rate)
