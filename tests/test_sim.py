"""Simulation: reproducible, conserves packages, and responds in the right direction.

Requires `dbt build` and `python -m analysis.stats`.
"""

import os
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from sim import sortline

ROOT = Path(__file__).resolve().parent.parent
REPS, SEED = 20, 11


@pytest.fixture(scope="module")
def fitted():
    model, extra = sortline.fit_model(
        os.environ.get("HUB_DB", str(ROOT / "warehouse" / "hub.duckdb")),
        ROOT / "analysis" / "stats_results.json",
    )
    ones = dict.fromkeys(sortline.SORTS, 1.0)
    halves = dict.fromkeys(sortline.SORTS, 0.5)
    return replace(model, calibration=ones, impact=halves), extra


def test_same_seed_same_result(fitted):
    model, extra = fitted
    inputs = extra["states"]["current"]["Night"]
    first = sortline.run(model, inputs, "typical", REPS, SEED)
    second = sortline.run(model, inputs, "typical", REPS, SEED)
    pd.testing.assert_frame_equal(first, second)


def test_packages_are_conserved(fitted):
    model, extra = fitted
    trace = sortline.simulate_many(model, extra["states"]["current"]["Day"], "typical", REPS, SEED)
    packages, backlog = sortline.flow(trace, 1.0, 0.5)
    np.testing.assert_allclose(packages + backlog, trace["arrivals"].sum(axis=1))
    assert (packages >= 0).all() and (backlog >= -1e-6).all()


def test_more_techs_means_less_downtime(fitted):
    model, extra = fitted
    inputs = extra["states"]["current"]["Night"]
    base = sortline.run(model, inputs, "typical", REPS, SEED)
    more = sortline.run(model, inputs, "typical", REPS, SEED, extra_techs=1)
    assert more.downtime.mean() < base.downtime.mean()
    assert more.packages.mean() >= base.packages.mean()


def test_extra_inductors_do_not_change_failures(fitted):
    model, extra = fitted
    inputs = extra["states"]["current"]["Night"]
    base = sortline.run(model, inputs, "peak", REPS, SEED)
    more = sortline.run(model, inputs, "peak", REPS, SEED, extra_inductors=2)
    pd.testing.assert_series_equal(base.downtime, more.downtime)
    assert more.packages.mean() > base.packages.mean()


def test_bisect_refuses_targets_outside_the_bracket():
    with pytest.raises(ValueError, match="outside bracket"):
        sortline.bisect(lambda x: x, 5.0, 0.0, 1.0, 5)
