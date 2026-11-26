"""Effects actually realized in the generated raw data, next to what the analysis estimated.

A planted setting ("Night repairs 35-45% longer") is not what one random seed delivers. This module measures
what is really in data/raw, using only the raw parquet files and its own code (no warehouse, no analysis
modules), and compares each analysis estimate with it.

    uv run python -m tests.realized      # writes docs/FINDINGS_CHECK.md
"""

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from generator.generate import RESPONSE_FACTOR

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
START = pd.Timestamp("2025-09-08")
CHANGE = pd.Timestamp("2025-11-17")  # planted day 70
SAME = "same calculation, independent code"
DIFFERENT = "different method"


@dataclass(frozen=True)
class Check:
    key: str
    effect: str
    planted: str
    realized: float
    estimate: float
    tolerance: float
    kind: str
    how: str

    @property
    def difference(self) -> float:
        return self.estimate - self.realized

    @property
    def passed(self) -> bool:
        return abs(self.difference) <= self.tolerance


def read(name: str) -> pd.DataFrame:
    return pd.read_parquet(RAW / f"{name}.parquet")


def sort_date(ts: pd.Series) -> pd.Series:
    return (ts - pd.Timedelta(hours=3)).dt.normalize()


def clean_events() -> pd.DataFrame:
    """Unplanned stops with swapped timestamps repaired and duplicates removed."""
    e = read("downtime_events")
    e = e.assign(start=e[["start_ts", "end_ts"]].min(axis=1), end=e[["start_ts", "end_ts"]].max(axis=1))
    e = e.sort_values("event_id").drop_duplicates(["asset_id", "start", "end"])
    e = e[~e.was_planned]
    return e.assign(
        minutes=(e.end - e.start).dt.total_seconds() / 60,
        date=sort_date(e.start),
        line=e.asset_id.str.rsplit("-", n=1).str[0],
    )


def mttr_checks(e: pd.DataFrame, found: dict) -> list[Check]:
    mean = e.groupby("sort").minutes.mean()
    staff = read("staffing")
    techs = staff[staff.area == "maintenance"][["date", "sort", "actual_hc"]]
    drawn = e.merge(techs, on=["date", "sort"], how="left", validate="many_to_one")
    multiplier = (
        ((1 + RESPONSE_FACTOR / drawn.actual_hc) / (1 + RESPONSE_FACTOR / 5)).groupby(drawn["sort"]).mean()
    )
    estimate = found["mttr"]["night_day_ratio"]
    return [
        Check(
            "mttr_raw",
            "Night / Day repair time (observed)",
            "1.35 to 1.45",
            mean["Night"] / mean["Day"],
            estimate,
            0.01,
            SAME,
            "ratio of mean stop length in the cleaned raw log",
        ),
        Check(
            "mttr_mechanism",
            "Night / Day repair time (planted multiplier as drawn)",
            "1.35 to 1.45",
            multiplier["Night"] / multiplier["Day"],
            estimate,
            0.07,
            DIFFERENT,
            "planted staffing multiplier averaged over the techs actually on shift, free of duration noise",
        ),
    ]


def line4_checks(e: pd.DataFrame, found: dict) -> list[Check]:
    t = read("throughput_hourly")
    t = t.assign(date=sort_date(t.ts_hour))
    daily = t.groupby(["date", "line"])[["jams", "packages_inducted"]].sum()
    rate = (daily.jams / daily.packages_inducted).unstack()
    relative = rate["L4"] / rate[["L1", "L2", "L5", "L6"]].mean(axis=1)
    day = (relative.index - START).days.to_numpy()
    slope, intercept = np.polyfit(day, relative.to_numpy(), 1)
    gearbox = e[(e.asset_id == "L4-GB") & (e.cause_code == "MINOR_STOP")]
    n = (gearbox.date - START).dt.days
    return [
        Check(
            "l4_jams",
            "Line 4 jam rate, end / start",
            "1.80",
            (intercept + slope * day.max()) / intercept,
            found["trend"]["by_line"]["L4"]["end_to_start_ratio"],
            0.20,
            DIFFERENT,
            "fitted trend of Line 4 relative to the unchanged lines (removes hub-wide movement)",
        ),
        Check(
            "l4_minor_stops",
            "Gearbox minor stops, last 30 days / first 30",
            "rises to 3.5x at the end",
            (n >= 90).sum() / (n < 30).sum(),
            found["trend"]["gearbox_minor_stops_last30"] / found["trend"]["gearbox_minor_stops_first30"],
            0.10,
            SAME,
            "counted in the cleaned raw log",
        ),
    ]


def photo_eye_checks(e: pd.DataFrame, found: dict) -> list[Check]:
    env = read("env_daily").set_index("date")
    daily = e[e.cause_code == "PHOTO_EYE"].groupby("date").size().reindex(env.index, fill_value=0)
    dusty = env.dust_index >= env.dust_index.quantile(0.8)
    return [
        Check(
            "pe_dust_lift",
            "Photo-eye stops, dustiest 20% of days / other days",
            "above 1",
            daily[dusty].mean() / daily[~dusty].mean(),
            found["pareto"]["dusty_day_lift"],
            0.02,
            SAME,
            "daily counts in the cleaned raw log against raw dust index",
        ),
        Check(
            "pe_share",
            "Photo-eye share of all stops, %",
            "largest by count",
            100 * (e.cause_code == "PHOTO_EYE").mean(),
            found["pareto"]["top_count_share_events"],
            0.5,
            SAME,
            "share of cleaned raw stops",
        ),
    ]


def line3_check(e: pd.DataFrame, found: dict) -> list[Check]:
    volume = read("volume_plan").groupby("date").planned_packages.sum()
    jam = e[(e.line == "L3") & e.cause_code.isin(["JAM", "BELT_TRACK"])]
    minutes = jam.groupby("date").minutes.sum().reindex(volume.index, fill_value=0)
    post = volume.index >= CHANGE
    expected = minutes[~post].sum() / volume[~post].sum() * volume[post].sum()
    return [
        Check(
            "l3_effect",
            "Line 3 jam-related downtime change, %",
            "-28 (rate x0.72)",
            100 * (minutes[post].sum() / expected - 1),
            found["intervention"]["did_pct"],
            10.0,
            DIFFERENT,
            "Line 3 minutes per planned package after vs before; uses no control lines",
        )
    ]


def throughput_checks(e: pd.DataFrame, found: dict) -> list[Check]:
    t = read("throughput_hourly")
    t = t.assign(date=sort_date(t.ts_hour))
    df = t.groupby(["date", "sort"], as_index=False).packages_sorted.sum()
    df = df.merge(read("volume_plan"), on=["date", "sort"], validate="one_to_one")
    staff = read("staffing")
    induct = staff[staff.area == "induct"][["date", "sort", "actual_hc"]]
    df = df.merge(induct, on=["date", "sort"], validate="one_to_one")
    downtime = e.groupby(["date", "sort"], as_index=False).minutes.sum()
    df = df.merge(downtime, on=["date", "sort"], validate="one_to_one")
    h = df.actual_hc - 24
    x = np.column_stack(
        [df.planned_packages, h, h**2, df.minutes, pd.get_dummies(df["sort"]).to_numpy(float)]
    ).astype(float)
    beta = np.linalg.lstsq(x, df.packages_sorted.to_numpy(float), rcond=None)[0]
    coef = found["regression"]["coef"]
    how = (
        "same model refitted with numpy on tables rebuilt from raw files; checks the pipeline, not the model"
    )
    return [
        Check(key, label, planted, float(beta[i]), coef[name], tol, SAME, how)
        for i, (key, label, planted, name, tol) in enumerate(
            [
                ("tp_volume", "Packages per planned package", "0.90", "planned_packages", 0.001),
                ("tp_hc", "Packages per inductor at 24", "196", "hc_c", 0.5),
                ("tp_hc2", "Inductors squared", "-7", "hc_c2", 0.05),
                ("tp_downtime", "Packages per downtime minute", "-12", "downtime_min", 0.05),
            ]
        )
    ]


def checks() -> list[Check]:
    found = json.loads((ROOT / "analysis" / "stats_results.json").read_text())
    events = clean_events()
    out = []
    for fn in (mttr_checks, line4_checks, photo_eye_checks, line3_check, throughput_checks):
        out.extend(fn(events, found))
    return out


def markdown(rows: list[Check]) -> str:
    table = "\n".join(
        f"| {c.effect} | {c.planted} | {c.realized:,.3f} | {c.estimate:,.3f} | {c.difference:+,.3f} "
        f"| {c.tolerance:g} | {c.kind} | {'pass' if c.passed else '**FAIL**'} |"
        for c in rows
    )
    notes = "\n".join(f"- **{c.effect}:** {c.how}." for c in rows)
    return f"""# Findings check: realized in the raw data vs estimated by the analysis

*Generated by `tests/realized.py`; `tests/test_findings.py` fails if any row is outside tolerance.*

| Effect | Planted setting | Realized in raw data | Analysis estimate | Difference | Tolerance \
| Kind of check | Result |
|---|---|---:|---:|---:|---:|---|---|
{table}

## How to read this
- **Planted setting** is what the generator was told to do. One random seed realizes something a little
  different, so the estimate is judged against the realized value.
- **Same calculation, independent code** rows catch pipeline errors (cleaning, joins, dates). Close agreement
  there is expected and says nothing about whether the method is right.
- **Different method** rows are the stronger evidence: the realized value is measured another way.

## How each realized value is measured
{notes}
"""


def main() -> None:
    rows = checks()
    (ROOT / "docs" / "FINDINGS_CHECK.md").write_text(markdown(rows))
    for c in rows:
        print(
            f"{c.effect:56s} realized {c.realized:10.3f}  estimate {c.estimate:10.3f}  "
            f"{'pass' if c.passed else 'FAIL'}"
        )


if __name__ == "__main__":
    main()
