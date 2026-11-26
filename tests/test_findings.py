"""Did the analysis recover the planted effects?

Two comparisons: stats output against the planted ranges in GROUND_TRUTH.md, and against the effect actually
realized in this seed's raw data (tests/realized.py).

Requires the pipeline to have run (analysis/stats_results.json).
"""

import json
import re
from pathlib import Path

import pytest

from tests import realized

ROOT = Path(__file__).resolve().parent.parent
REALIZED_KEYS = [
    "mttr_raw",
    "mttr_mechanism",
    "l4_jams",
    "l4_minor_stops",
    "pe_dust_lift",
    "pe_share",
    "l3_effect",
    "tp_volume",
    "tp_hc",
    "tp_hc2",
    "tp_downtime",
]


@pytest.fixture(scope="module")
def truth() -> dict:
    text = (ROOT / "generator" / "GROUND_TRUTH.md").read_text()
    return json.loads(re.search(r"```json\n(.*?)```", text, re.S).group(1))


@pytest.fixture(scope="module")
def found() -> dict:
    path = ROOT / "analysis" / "stats_results.json"
    if not path.exists():
        pytest.fail("run `python -m analysis.stats` first")
    return json.loads(path.read_text())


def test_night_repairs_are_longer(truth, found):
    mttr = found["mttr"]
    bounds = truth["night_day_mttr_ratio"]
    assert mttr["longest_sort"] == "Night"
    assert bounds["min"] <= mttr["night_day_ratio"] <= bounds["max"]
    assert mttr["welch_p"] < 0.01
    night_day = next(p for p in mttr["tukey_log"] if {p["a"], p["b"]} == {"Night", "Day"})
    assert night_day["significant"]


def test_line4_is_degrading(truth, found):
    t, trend = truth["line4"], found["trend"]
    assert trend["rising_lines"] == [t["line"]]
    ratio = trend["by_line"][t["line"]]["end_to_start_ratio"]
    assert t["min_end_to_start_jam_ratio"] <= ratio <= t["max_end_to_start_jam_ratio"]
    assert trend["points_above_ucl"] >= 5
    assert trend["gearbox_minor_stops_last30"] > 1.5 * trend["gearbox_minor_stops_first30"]


def test_photo_eye_is_frequent_not_costly_and_dust_driven(truth, found):
    t, pareto = truth["photo_eye"], found["pareto"]
    assert pareto["top_by_count"] == t["top_by_count"]
    assert pareto["top_by_minutes"] != t["top_by_count"]
    assert pareto["dust_correlation"] >= t["min_dust_correlation"]
    assert pareto["dust_rate_ratio_ci"][0] > 1


def test_line3_pm_change_reduced_jam_downtime(truth, found):
    t, effect = truth["line3_intervention"], found["intervention"]
    assert effect["line"] == t["line"]
    assert effect["change_date"] == t["start_date"]
    assert t["min_reduction"] <= -effect["did_pct"] / 100 <= t["max_reduction"]
    assert effect["did_ci"][1] < 0, "difference-in-differences interval should exclude zero"
    assert effect["parallel_trend_p"] > 0.05


@pytest.mark.parametrize(
    ("term", "found_key"),
    [("volume", "planned_packages"), ("induct_hc_squared", "hc_c2"), ("downtime_min", "downtime_min")],
)
def test_throughput_coefficients(truth, found, term, found_key):
    t = truth["throughput"][term]
    assert abs(found["regression"]["coef"][found_key] - t["true"]) <= t["tol"]


def test_staffing_has_diminishing_returns(truth, found):
    t = truth["throughput"]["induct_hc_marginal_at_24"]
    reg = found["regression"]
    assert abs(reg["marginal_per_sort_at_ref"] - t["true"]) <= t["tol"]
    assert reg["coef"]["hc_c2"] < 0
    assert reg["ci"]["hc_c2"][1] < 0


def test_analysis_code_never_reads_ground_truth():
    for folder in ("analysis", "sim", "report", "dbt/models", "tableau"):
        for path in (ROOT / folder).rglob("*"):
            if path.suffix in {".py", ".sql"}:
                source = path.read_text()
                assert "GROUND_TRUTH" not in source and "generator." not in source, path


@pytest.fixture(scope="module")
def realized_checks() -> dict:
    return {c.key: c for c in realized.checks()}


@pytest.mark.parametrize("key", REALIZED_KEYS)
def test_estimate_matches_effect_realized_in_raw_data(realized_checks, key, record_property):
    c = realized_checks[key]
    record_property("realized", c.realized)
    record_property("estimate", c.estimate)
    report = f"{c.effect}: realized {c.realized:.4f}, estimate {c.estimate:.4f}, tolerance {c.tolerance}"
    print(report)  # shown with `pytest -s`; the full table is docs/FINDINGS_CHECK.md
    assert c.passed, report


def test_every_realized_check_is_tested(realized_checks):
    assert set(realized_checks) == set(REALIZED_KEYS)
