"""Synthetic data generator for a generic regional parcel sort hub.

Everything here is invented. Same seed, same bytes.

    uv run python -m generator.generate --seed 42 --out data/raw
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

START_DATE = "2025-09-08"
N_DAYS = 120
SORT_HOURS = 5

# Sort profiles. `volume`, `induct_hc` are typical-day levels.
SORTS = {
    "Preload": {"start": 3, "volume": 36_000, "induct_hc": 26, "sort_hc": 40, "load_hc": 60, "maint_hc": 4},
    "Day": {"start": 10, "volume": 24_000, "induct_hc": 18, "sort_hc": 28, "load_hc": 34, "maint_hc": 5},
    "Twilight": {"start": 16, "volume": 40_000, "induct_hc": 28, "sort_hc": 44, "load_hc": 66, "maint_hc": 4},
    "Night": {"start": 22, "volume": 30_000, "induct_hc": 22, "sort_hc": 34, "load_hc": 48, "maint_hc": 3},
}
LINES = [f"L{i}" for i in range(1, 7)]
UNITS = LINES + ["SORTER"]
ASSET_TYPES = {
    "belt_conveyor": ("BC", "Medium"),
    "induction_merge": ("IM", "Medium"),
    "photo_eye_array": ("PE", "Low"),
    "vfd_drive": ("VF", "High"),
    "gearbox": ("GB", "High"),
    "scanner_tunnel": ("ST", "Medium"),
}

# (asset_type, cause_code, events per unit per typical sort, mean hands-on minutes)
FAILURE_MODES = [
    ("photo_eye_array", "PHOTO_EYE", 4.00, 2.5),
    ("belt_conveyor", "JAM", 1.60, 5.0),
    ("induction_merge", "JAM", 0.80, 5.0),
    ("belt_conveyor", "BELT_TRACK", 0.60, 8.0),
    ("belt_conveyor", "E_STOP", 0.30, 3.0),
    ("induction_merge", "MERGE_FAULT", 0.35, 7.0),
    ("vfd_drive", "VFD_FAULT", 0.18, 18.0),
    ("gearbox", "GEARBOX", 0.05, 30.0),
    ("gearbox", "MINOR_STOP", 0.20, 4.0),
    ("scanner_tunnel", "SCANNER", 0.40, 5.0),
]
CAUSE_DETAILS = {
    "PHOTO_EYE": ["Dirty lens", "Misaligned sensor", "Blocked eye", "Reflector fault"],
    "JAM": ["Package jam at transfer", "Oversize item jam", "Bag strap caught", "Pile-up at merge"],
    "BELT_TRACK": ["Belt mistracking", "Belt edge rubbing", "Lagging worn"],
    "E_STOP": ["E-stop pulled", "Pull cord tripped"],
    "MERGE_FAULT": ["Gapping fault", "Merge timing fault", "Zone controller fault"],
    "VFD_FAULT": ["Overcurrent trip", "Overtemp trip", "Comm loss"],
    "GEARBOX": ["Oil leak", "Bearing noise", "Output shaft fault"],
    "MINOR_STOP": ["Motor overload reset", "Drive stall", "Vibration stop"],
    "SCANNER": ["No-read spike", "Camera fault", "Dimensioner fault"],
    "PM": ["Scheduled preventive maintenance"],
}
JAM_RELATED = {"JAM", "BELT_TRACK"}

# ---- planted effects (documented in GROUND_TRUTH.md) ----
RESPONSE_FACTOR = 6.8  # duration multiplier: (1 + RESPONSE_FACTOR / techs), scaled to 1 at 5 techs
L4_JAM_GROWTH = 0.80  # Line 4 jam rate multiplier rises linearly to 1 + this
L4_MINOR_STOP_GROWTH = 2.50
INTERVENTION_DAY = 70  # zero-based day index
L3_JAM_MULTIPLIER = 0.72
TP_VOLUME = 0.90  # packages sorted per planned/arrived package
TP_HC = 14.0  # throughput(h) term: TP_HC * (TP_HC_VERTEX * h - h**2 / 2)
TP_HC_VERTEX = 38.0
TP_DOWNTIME = 12.0  # packages lost per unplanned downtime minute
JAMS_PER_1000 = 1.5

PM_PLAN = {  # asset_type: (pm_type, interval_days, mean_duration_min)
    "belt_conveyor": ("BELT_TRACKING", 7.0, 30),
    "photo_eye_array": ("LENS_CLEANING", 7.0, 20),
    "scanner_tunnel": ("SCANNER_CALIBRATION", 14.0, 35),
    "gearbox": ("GEARBOX_INSPECTION", 28.0, 45),
    "vfd_drive": ("VFD_INSPECTION", 28.0, 30),
    "induction_merge": ("MERGE_ADJUSTMENT", 14.0, 25),
}


def asset_id(unit: str, asset_type: str) -> str:
    return f"{unit}-{ASSET_TYPES[asset_type][0]}"


def build_equipment(rng: np.random.Generator) -> pd.DataFrame:
    rows = []
    for unit in UNITS:
        for asset_type, (_, criticality) in ASSET_TYPES.items():
            rows.append(
                {
                    "asset_id": asset_id(unit, asset_type),
                    "line": unit,
                    "asset_type": asset_type,
                    "install_year": int(rng.integers(2011, 2024)),
                    "criticality": "High" if unit == "SORTER" else criticality,
                }
            )
    df = pd.DataFrame(rows)
    df.loc[df.asset_id == "L4-GB", "install_year"] = 2012
    return df


def season_factor(date: pd.Timestamp) -> float:
    md = (date.month, date.day)
    if md == (11, 27):
        return 0.62
    if md == (12, 25):
        return 0.58
    if md == (1, 1):
        return 0.66
    if (12, 1) <= md <= (12, 7):
        return 1.40
    if (12, 8) <= md <= (12, 23):
        return 1.28
    if (11, 17) <= md <= (11, 30):
        return 1.08
    if md >= (12, 26) or md <= (1, 7):
        return 1.05
    return 1.0


def build_environment(rng: np.random.Generator, dates: pd.DatetimeIndex) -> pd.DataFrame:
    dust, humidity = [], []
    d, h = 35.0, 55.0
    for _ in dates:
        d = 35 + 0.5 * (d - 35) + rng.normal(0, 9)
        spike = rng.uniform(20, 45) if rng.random() < 0.14 else 0.0
        h = 55 + 0.6 * (h - 55) + rng.normal(0, 9)
        dust.append(round(float(np.clip(d + spike, 5, 100)), 1))
        humidity.append(round(float(np.clip(h - 0.25 * spike, 15, 95)), 1))
    return pd.DataFrame({"date": dates, "humidity_pct": humidity, "dust_index": dust})


def build_plan_and_staffing(rng, dates):
    volume, staffing = [], []
    weekday = [0.95, 1.05, 1.05, 1.0, 1.0, 0.82, 0.72]
    for date in dates:
        for sort, p in SORTS.items():
            factor = weekday[date.day_of_week] * season_factor(date)
            planned = int(round(p["volume"] * factor * rng.normal(1, 0.04), -1))
            volume.append({"date": date, "sort": sort, "planned_packages": planned})
            ratio = planned / p["volume"]
            for area in ("induct", "sort", "load"):
                scheduled = int(round(p[f"{area}_hc"] * ratio**0.5))
                if area == "induct":
                    actual = int(np.clip(round(scheduled + rng.normal(-0.5, 3.8)), 10, 37))
                else:
                    actual = int(max(5, round(scheduled * rng.normal(0.97, 0.05))))
                staffing.append(
                    {"date": date, "sort": sort, "area": area, "scheduled_hc": scheduled, "actual_hc": actual}
                )
            scheduled = p["maint_hc"]
            actual = scheduled + int(rng.choice([-1, 0, 1], p=[0.12, 0.80, 0.08]))
            staffing.append(
                {
                    "date": date,
                    "sort": sort,
                    "area": "maintenance",
                    "scheduled_hc": scheduled,
                    "actual_hc": actual,
                }
            )
    return pd.DataFrame(volume), pd.DataFrame(staffing)


def rate_multiplier(unit, cause, day, volume_ratio, env_row) -> float:
    m = 1.0
    if cause in JAM_RELATED:
        m *= volume_ratio
        if unit == "L3" and day >= INTERVENTION_DAY:
            m *= L3_JAM_MULTIPLIER
    if unit == "L4":
        progress = day / (N_DAYS - 1)
        if cause == "JAM":
            m *= 1 + L4_JAM_GROWTH * progress
        if cause == "MINOR_STOP":
            m *= 1 + L4_MINOR_STOP_GROWTH * progress
    if cause == "PHOTO_EYE":
        m *= 1 + 0.025 * max(0.0, env_row.dust_index - 40) + 0.008 * max(0.0, 40 - env_row.humidity_pct)
    return m


def build_events(rng, dates, volume, staffing, env):
    vol = volume.set_index(["date", "sort"]).planned_packages
    maint = staffing[staffing.area == "maintenance"].set_index(["date", "sort"]).actual_hc
    sigma = 0.6
    events = []
    for day, date in enumerate(dates):
        env_row = env.iloc[day]
        for sort, p in SORTS.items():
            ratio = vol[(date, sort)] / p["volume"]
            techs = maint[(date, sort)]
            staffing_mult = (1 + RESPONSE_FACTOR / techs) / (1 + RESPONSE_FACTOR / 5)
            window_start = date + pd.Timedelta(hours=p["start"])
            for unit in UNITS:
                for asset_type, cause, rate, mean_min in FAILURE_MODES:
                    n = rng.poisson(rate * rate_multiplier(unit, cause, day, ratio, env_row))
                    for _ in range(n):
                        offset = int(rng.integers(0, SORT_HOURS * 3600 - 60))
                        minutes = rng.lognormal(np.log(mean_min) - sigma**2 / 2, sigma) * staffing_mult
                        seconds = max(30, int(round(minutes * 60)))
                        start = window_start + pd.Timedelta(seconds=offset)
                        responders = 1 + int(rng.random() < min(0.75, minutes / 40))
                        detail = CAUSE_DETAILS[cause][rng.integers(len(CAUSE_DETAILS[cause]))]
                        events.append(
                            (
                                asset_id(unit, asset_type),
                                start,
                                start + pd.Timedelta(seconds=seconds),
                                cause,
                                detail,
                                responders,
                                sort,
                                False,
                                date,
                            )
                        )
    cols = [
        "asset_id",
        "start_ts",
        "end_ts",
        "cause_code",
        "cause_detail",
        "responder_count",
        "sort",
        "was_planned",
        "_sort_date",
    ]
    return pd.DataFrame(events, columns=cols)


def build_pm(rng, dates, equipment):
    pm, planned = [], []
    for i, asset in enumerate(equipment.itertuples()):
        pm_type, interval, mean_min = PM_PLAN[asset.asset_type]
        day = float(i % 7)
        while day < len(dates):
            d = int(day)
            duration = int(max(10, round(rng.normal(mean_min, 5))))
            pm.append(
                {"asset_id": asset.asset_id, "date": dates[d], "pm_type": pm_type, "duration_min": duration}
            )
            if asset.asset_type in ("gearbox", "vfd_drive"):
                start = dates[d] + pd.Timedelta(hours=8, minutes=15)
                planned.append(
                    (
                        asset.asset_id,
                        start,
                        start + pd.Timedelta(minutes=duration),
                        "PM",
                        CAUSE_DETAILS["PM"][0],
                        1,
                        "Day",
                        True,
                        dates[d],
                    )
                )
            step = interval
            # The planted intervention: Line 3 belt tracking goes from weekly to twice weekly.
            if asset.asset_id == "L3-BC" and day + 0.01 >= INTERVENTION_DAY:
                step = 3.5
            elif asset.asset_id == "L3-BC" and day + interval > INTERVENTION_DAY:
                step = INTERVENTION_DAY - day
            day += step
    pm_df = pd.DataFrame(pm).sort_values(["date", "asset_id"], ignore_index=True)
    return pm_df, planned


def minutes_by_hour(events: pd.DataFrame) -> dict:
    """Downtime minutes per (sort_date, sort, unit, hour index)."""
    out: dict = {}
    for e in events.itertuples():
        window_start = e._9 + pd.Timedelta(hours=SORTS[e.sort]["start"])
        s = (e.start_ts - window_start).total_seconds() / 60
        t = (e.end_ts - window_start).total_seconds() / 60
        unit = e.asset_id.rsplit("-", 1)[0]
        for h in range(int(s // 60), min(SORT_HOURS - 1, int(t // 60)) + 1):
            overlap = min(t, (h + 1) * 60) - max(s, h * 60)
            if overlap > 0:
                key = (e._9, e.sort, unit, h)
                out[key] = out.get(key, 0.0) + overlap
    return out


def build_throughput(rng, dates, volume, staffing, env, events):
    vol = volume.set_index(["date", "sort"]).planned_packages
    induct = staffing[staffing.area == "induct"].set_index(["date", "sort"]).actual_hc
    # cause_detail is irrelevant here; column order keeps `_sort_date` at namedtuple position 9
    total_dt = (
        events.assign(minutes=(events.end_ts - events.start_ts).dt.total_seconds() / 60)
        .groupby(["_sort_date", "sort"])
        .minutes.sum()
    )
    by_hour = minutes_by_hour(events)
    profile = np.array([0.17, 0.22, 0.23, 0.21, 0.17])

    def hc_term(h):
        return TP_HC * (TP_HC_VERTEX * h - h**2 / 2)

    rows = []
    for day, date in enumerate(dates):
        dusty = env.dust_index.iloc[day] > 60
        for sort, p in SORTS.items():
            arrived = vol[(date, sort)] * rng.normal(1, 0.025)
            base = (0.97 - TP_VOLUME) * p["volume"] - hc_term(p["induct_hc"]) + TP_DOWNTIME * 270
            total = (
                TP_VOLUME * arrived
                + hc_term(induct[(date, sort)])
                + base
                - TP_DOWNTIME * total_dt.get((date, sort), 0.0)
                + rng.normal(0, 300)
            )
            total = int(round(min(total, 1.02 * arrived)))
            weights = np.zeros((SORT_HOURS, len(LINES)))
            for h in range(SORT_HOURS):
                sorter_frac = min(1.0, by_hour.get((date, sort, "SORTER", h), 0.0) / 60)
                for j, line in enumerate(LINES):
                    frac = min(1.0, by_hour.get((date, sort, line, h), 0.0) / 60)
                    weights[h, j] = (
                        profile[h] * max(0.05, 1 - 0.8 * frac - 0.5 * sorter_frac) * rng.normal(1, 0.04)
                    )
            counts = rng.multinomial(total, (weights / weights.sum()).ravel()).reshape(weights.shape)
            for h in range(SORT_HOURS):
                ts = date + pd.Timedelta(hours=p["start"] + h)
                for j, line in enumerate(LINES):
                    sorted_n = int(counts[h, j])
                    inducted = sorted_n + int(rng.binomial(sorted_n, 0.004))
                    jam_rate = JAMS_PER_1000
                    if line == "L4":
                        jam_rate *= 1 + L4_JAM_GROWTH * day / (N_DAYS - 1)
                    if line == "L3" and day >= INTERVENTION_DAY:
                        jam_rate *= L3_JAM_MULTIPLIER
                    rows.append(
                        {
                            "ts_hour": ts,
                            "sort": sort,
                            "line": line,
                            "packages_inducted": inducted,
                            "packages_sorted": sorted_n,
                            "missorts": int(rng.binomial(sorted_n, 0.0039 if sort == "Night" else 0.0035)),
                            "jams": int(rng.poisson(jam_rate * inducted / 1000)),
                            "recirculations": int(rng.binomial(inducted, 0.024 if dusty else 0.018)),
                        }
                    )
    return pd.DataFrame(rows).sort_values(["ts_hour", "line"], ignore_index=True)


def add_dirt(rng, events: pd.DataFrame) -> pd.DataFrame:
    """Inject the data-quality problems staging has to clean."""
    df = events.sort_values(["start_ts", "asset_id", "end_ts"], ignore_index=True)
    df.insert(0, "event_id", [f"E{i:07d}" for i in range(1, len(df) + 1)])
    df = df.drop(columns="_sort_date")
    unplanned = np.flatnonzero(~df.was_planned.to_numpy())
    n = len(unplanned)
    nulls = rng.choice(unplanned, size=int(n * 0.012), replace=False)
    df.loc[nulls, "cause_code"] = None
    swapped = rng.choice(unplanned, size=int(n * 0.005), replace=False)
    df.loc[swapped, ["start_ts", "end_ts"]] = df.loc[swapped, ["end_ts", "start_ts"]].to_numpy()
    exact = df.loc[rng.choice(unplanned, size=int(n * 0.006), replace=False)]
    relogged = df.loc[rng.choice(unplanned, size=int(n * 0.004), replace=False)].copy()
    relogged["event_id"] = [f"E{len(df) + i:07d}" for i in range(1, len(relogged) + 1)]
    out = pd.concat([df, exact, relogged], ignore_index=True)
    return out.sort_values(["start_ts", "event_id"], ignore_index=True)


def generate(seed: int = 42) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    dates = pd.date_range(START_DATE, periods=N_DAYS, freq="D")
    equipment = build_equipment(rng)
    env = build_environment(rng, dates)
    volume, staffing = build_plan_and_staffing(rng, dates)
    events = build_events(rng, dates, volume, staffing, env)
    pm_log, planned = build_pm(rng, dates, equipment)
    throughput = build_throughput(rng, dates, volume, staffing, env, events)
    events = pd.concat([events, pd.DataFrame(planned, columns=events.columns)], ignore_index=True)
    return {
        "dim_equipment": equipment,
        "staffing": staffing,
        "volume_plan": volume,
        "throughput_hourly": throughput,
        "downtime_events": add_dirt(rng, events),
        "pm_log": pm_log,
        "env_daily": env,
    }


def write(tables: dict[str, pd.DataFrame], out: Path, seed: int) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"seed": seed, "tables": {}}
    for name, df in tables.items():
        csv = df.to_csv(index=False, date_format="%Y-%m-%d %H:%M:%S", lineterminator="\n").encode()
        (out / f"{name}.csv").write_bytes(csv)
        df.to_parquet(out / f"{name}.parquet", index=False)
        manifest["tables"][name] = {"rows": len(df), "sha256": hashlib.sha256(csv).hexdigest()}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=Path, default=Path("data/raw"))
    args = parser.parse_args()
    started = time.time()
    manifest = write(generate(args.seed), args.out, args.seed)
    for name, info in manifest["tables"].items():
        print(f"{name:20s} {info['rows']:>8,d} rows  sha256={info['sha256'][:12]}")
    print(f"done in {time.time() - started:.1f}s (seed {args.seed})")


if __name__ == "__main__":
    main()
