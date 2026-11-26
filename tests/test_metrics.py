"""Metric math: recompute the marts in pandas, independently of the SQL. Requires `dbt build`."""

import os
from pathlib import Path

import duckdb
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
DB = Path(os.environ.get("HUB_DB", ROOT / "warehouse" / "hub.duckdb"))


@pytest.fixture(scope="module")
def con():
    if not DB.exists():
        pytest.fail("run `dbt build` first")
    connection = duckdb.connect(str(DB), read_only=True)
    yield connection
    connection.close()


@pytest.fixture(scope="module")
def raw_clean() -> pd.DataFrame:
    """The staging rules re-implemented from scratch."""
    df = pd.read_parquet(ROOT / "data" / "raw" / "downtime_events.parquet")
    start = df[["start_ts", "end_ts"]].min(axis=1)
    end = df[["start_ts", "end_ts"]].max(axis=1)
    df = df.assign(start_ts=start, end_ts=end)
    df = df.sort_values("event_id").drop_duplicates(["asset_id", "start_ts", "end_ts"])
    return df.assign(minutes=(df.end_ts - df.start_ts).dt.total_seconds() / 60)


def test_clean_row_count(con, raw_clean):
    assert con.execute("select count(*) from fct_downtime").fetchone()[0] == len(raw_clean)


def test_mtbf_mttr_availability(con, raw_clean):
    mart = con.execute("select * from mart_equipment_reliability").df().set_index("asset_id")
    failures = raw_clean[~raw_clean.was_planned].groupby("asset_id").minutes.agg(["size", "sum"])
    scheduled = 120 * 4 * 300
    expected = pd.DataFrame(
        {
            "mttr_min": failures["sum"] / failures["size"],
            "mtbf_hours": (scheduled - failures["sum"]) / failures["size"] / 60,
            "availability_pct": 100 * (1 - failures["sum"] / scheduled),
        }
    )
    pd.testing.assert_frame_equal(
        mart[expected.columns].sort_index(), expected.sort_index(), check_names=False, rtol=1e-6
    )


def test_sort_kpis(con):
    k = con.execute("select * from mart_sort_kpis").df()
    assert (k.pplh - k.packages_sorted / (k.total_hc * 5)).abs().max() < 1e-9
    assert (k.plan_attainment_pct - 100 * k.packages_sorted / k.planned_packages).abs().max() < 1e-9
    assert (k.missort_rate - k.missorts / k.packages_sorted).abs().max() < 1e-12
    raw = pd.read_parquet(ROOT / "data" / "raw" / "throughput_hourly.parquet")
    assert k.packages_sorted.sum() == raw.packages_sorted.sum()


def test_pareto(con, raw_clean):
    pareto = con.execute("select * from mart_pareto_causes order by rank_by_minutes").df()
    expected = (
        raw_clean[~raw_clean.was_planned]
        .assign(cause_code=lambda d: d.cause_code.fillna("UNKNOWN"))
        .groupby("cause_code")
        .minutes.sum()
        .sort_values(ascending=False)
    )
    assert list(pareto.cause_code) == list(expected.index)
    assert pareto.cumulative_pct_of_minutes.iloc[-1] == pytest.approx(100)
    assert pareto.cumulative_pct_of_minutes.is_monotonic_increasing
