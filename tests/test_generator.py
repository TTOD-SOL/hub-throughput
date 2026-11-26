import json

import pandas as pd
import pytest

from generator.generate import generate, write


@pytest.fixture(scope="module")
def tables():
    return generate(seed=42)


def test_same_seed_same_checksums(tables, tmp_path):
    first = write(tables, tmp_path / "a", 42)
    second = write(generate(seed=42), tmp_path / "b", 42)
    assert first == second
    assert json.loads((tmp_path / "a" / "manifest.json").read_text()) == first


def test_different_seed_differs(tables):
    other = generate(seed=7)
    assert not other["throughput_hourly"].equals(tables["throughput_hourly"])


def test_expected_shapes(tables):
    assert len(tables["dim_equipment"]) == 42
    assert len(tables["volume_plan"]) == 120 * 4
    assert len(tables["staffing"]) == 120 * 4 * 4
    assert len(tables["throughput_hourly"]) == 120 * 4 * 5 * 6
    assert tables["downtime_events"].asset_id.isin(tables["dim_equipment"].asset_id).all()


def test_dirty_records_are_present(tables):
    events = tables["downtime_events"]
    assert (events.end_ts < events.start_ts).sum() > 0
    assert events.cause_code.isna().sum() > 0
    assert events.event_id.duplicated().sum() > 0


def test_counts_are_physical(tables):
    t = tables["throughput_hourly"]
    assert (t.packages_sorted >= 0).all()
    assert (t.packages_inducted >= t.packages_sorted).all()
    assert (t.missorts <= t.packages_sorted).all()
    assert pd.notna(t).all().all()
