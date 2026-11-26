"""SimPy model of one sort: six induction lines feeding a sorter, with failures and limited maintenance techs.

Every input is fitted from the warehouse marts and analysis/stats_results.json.

    uv run python -m sim.sortline                 # 300 replications
    uv run python -m sim.sortline --reps 20       # quick run (CI)
"""

from __future__ import annotations

import argparse
import json
import os
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import simpy

ROOT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
SORTS = ["Preload", "Day", "Twilight", "Night"]
LINES = [f"L{i}" for i in range(1, 7)]
SORT_MIN = 300
PEAK_THRESHOLD = 1.15  # planned volume vs the sort's median
JAM_RELATED = ("JAM", "BELT_TRACK")
RECENT_DAYS = 30
CALIBRATION_REPS = 200  # fixed, so quick runs (--reps 30) calibrate exactly like full runs
ARRIVAL_MIN = 180  # staged freight is all on the dock by this minute (assumption)


# ---------------------------------------------------------------------------
# Fitting
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Asset:
    asset_id: str
    line: str
    causes: tuple[str, ...]
    rates: tuple[float, ...]  # failures per operating minute at typical volume


@dataclass(frozen=True)
class SortInputs:
    sort: str
    assets: tuple[Asset, ...]
    days: pd.DataFrame  # one row per historical sort: volume, staffing, dust multiplier, peak flag
    pace_profile: np.ndarray  # share of a sort's processing capacity in each of the 300 minutes
    median_volume: float
    total_hc: dict  # {demand: mean total headcount}


@dataclass(frozen=True)
class Model:
    sorts: dict[str, SortInputs]
    response: float  # alpha in duration = hands-on * (1 + alpha / techs)
    hands_on: dict[str, tuple[float, float]]  # cause -> (log mean, log sd) of hands-on minutes
    regression: dict
    pm_effect: float  # relative change in jam-related stops from the PM change
    changed_line: str
    worst_line: str
    pm_effect_low: float  # weakest end of the measured effect's 95% interval
    calibration: dict[str, float] = field(default_factory=dict)  # capacity factor per sort
    impact: dict[str, float] = field(default_factory=dict)  # share of capacity a stop removes


def fit_response(events: pd.DataFrame, by_sort: bool) -> float:
    """Least squares on log duration: cause effect (optionally cause x sort) + log(1 + alpha / techs)."""
    keys = ["cause_code", "sort_name"] if by_sort else ["cause_code"]
    log_d = np.log(events.duration_min)
    best = None
    for alpha in np.arange(0.0, 30.01, 0.1):
        resid = log_d - np.log1p(alpha / events.maintenance_hc)
        sse = float(((resid - resid.groupby([events[k] for k in keys]).transform("mean")) ** 2).sum())
        if best is None or sse < best[0]:
            best = (sse, float(alpha))
    return best[1]


def fit_model(db: str, stats_path: Path) -> tuple[Model, dict]:
    con = duckdb.connect(db, read_only=True, config={"threads": 1})
    events = con.execute("select * from fct_downtime where is_failure order by event_id").df()
    kpis = con.execute("select * from mart_sort_kpis order by sort_name, sort_date").df()
    hourly = con.execute(
        """select sort_name, hour(ts_hour - interval (case sort_name when 'Preload' then 3 when 'Day' then 10
                  when 'Twilight' then 16 else 22 end) hour) as hour_index, sum(packages_inducted) as n
           from stg_throughput_hourly group by all order by all"""
    ).df()
    assets = con.execute("select asset_id, line from stg_equipment order by asset_id").df()
    pm = con.execute("select * from stg_pm_log").df()
    stats = json.loads(stats_path.read_text())

    response = fit_response(events, by_sort=False)
    response_within = fit_response(events, by_sort=True)
    wrench = np.log(events.duration_min / (1 + response / events.maintenance_hc))
    hands_on = {c: (float(g.mean()), float(g.std())) for c, g in wrench.groupby(events.cause_code)}

    changed = stats["intervention"]["line"]
    worst = stats["trend"]["worst_line"]
    change_day = int((pd.Timestamp(stats["intervention"]["change_date"]) - kpis.sort_date.min()).days)
    last_day = int(kpis.day_index.max())

    sorts = {}
    for sort in SORTS:
        k = kpis[kpis.sort_name == sort].reset_index(drop=True)
        median = float(k.planned_packages.median())
        e = events[events.sort_name == sort]
        pe = e[e.cause_code == "PHOTO_EYE"].groupby("day_index").size()
        pe = pe.reindex(k.day_index, fill_value=0).to_numpy(float)
        days = k[
            [
                "day_index",
                "planned_packages",
                "induct_hc",
                "maintenance_hc",
                "packages_sorted",
                "downtime_min",
            ]
        ].copy()
        days["volume_ratio"] = days.planned_packages / median
        days["dust_multiplier"] = pe / pe.mean()
        days["peak"] = days.volume_ratio >= PEAK_THRESHOLD
        profile = hourly[hourly.sort_name == sort].sort_values("hour_index").n.to_numpy(float)
        sorts[sort] = SortInputs(
            sort=sort,
            assets=(),
            days=days,
            pace_profile=np.repeat(profile / profile.sum() / 60, 60),
            median_volume=median,
            total_hc={
                "typical": float(k.total_hc[~days.peak].mean()),
                "peak": float(k.total_hc[days.peak].mean()),
            },
        )

    def rate(e: pd.DataFrame, s: SortInputs, asset: str, cause: str, first: int, last: int) -> float:
        d = s.days[(s.days.day_index >= first) & (s.days.day_index <= last)]
        # jam-related stops scale with volume, so their exposure is volume-weighted operating time
        exposure = SORT_MIN * (d.volume_ratio.sum() if cause in JAM_RELATED else len(d))
        hit = (e.asset_id == asset) & (e.cause_code == cause) & e.day_index.between(first, last)
        return float(hit.sum()) / exposure

    states: dict[str, dict] = {"observed": {}, "current": {}, "reset": {}}
    for sort, s in sorts.items():
        e = events[events.sort_name == sort]
        for state in states:
            built = []
            for a in assets.itertuples():
                causes = sorted(e.cause_code[e.asset_id == a.asset_id].unique())
                rates = []
                for cause in causes:
                    first, last = 0, last_day
                    degrading = a.line == worst and (a.asset_id.endswith("-GB") or cause == "JAM")
                    if state != "observed" and degrading:
                        # today's condition, or the condition at the start of the window after a rebuild
                        first, last = (
                            (last_day - RECENT_DAYS + 1, last_day)
                            if state == "current"
                            else (0, RECENT_DAYS - 1)
                        )
                    elif state != "observed" and a.line == changed and cause in JAM_RELATED:
                        first = change_day
                    rates.append(rate(e, s, a.asset_id, cause, first, last))
                built.append(Asset(a.asset_id, a.line, tuple(causes), tuple(rates)))
            states[state][sort] = replace(s, assets=tuple(built))

    model = Model(
        sorts=states["observed"],
        response=response,
        hands_on=hands_on,
        regression=stats["regression"],
        pm_effect=stats["intervention"]["did_pct"] / 100,
        changed_line=changed,
        worst_line=worst,
        pm_effect_low=stats["intervention"]["did_pct_ci"][1] / 100,
    )
    night = events[events.sort_name == "Night"]
    extra = {
        "states": states,
        "response_alpha": response,
        "response_alpha_within_sort": response_within,
        "night_mttr_by_techs": {
            int(n): {"stops": int(len(g)), "mttr": float(g.duration_min.mean())}
            for n, g in night.groupby("maintenance_hc")
        },
        "pm_visit_min": float(pm.duration_min[pm.pm_type == "BELT_TRACKING"].mean()),
        "peak_days_in_window": int(
            kpis.assign(
                peak=kpis.planned_packages
                >= PEAK_THRESHOLD * kpis.groupby("sort_name").planned_packages.transform("median")
            )
            .groupby("sort_date")
            .peak.max()
            .sum()
        ),
    }
    return model, extra


# ---------------------------------------------------------------------------
# Simulation
# ---------------------------------------------------------------------------
class Unit:
    """A line (or the sorter). It is down while any of its assets is down."""

    def __init__(self, env: simpy.Environment):
        self.env = env
        self.open_stops = 0
        self.down_since = 0.0
        self.down_total = 0.0

    def stop(self) -> None:
        if self.open_stops == 0:
            self.down_since = self.env.now
        self.open_stops += 1

    def start(self) -> None:
        self.open_stops -= 1
        if self.open_stops == 0:
            self.down_total += self.env.now - self.down_since

    def down_until_now(self) -> float:
        return self.down_total + (self.env.now - self.down_since if self.open_stops else 0.0)


def capacity_per_sort(model: Model, sort: str, volume: float, hc: float) -> float:
    """Expected packages for a sort with no downtime, from the fitted regression."""
    reg = model.regression
    p, ref = reg["all_params"], reg["hc_ref"]
    offset = p["Intercept"] + p.get(f"C(sort_name)[T.{sort}]", 0.0)
    h = min(hc, reg["saturation_hc"])
    return offset + p["planned_packages"] * volume + p["hc_c"] * (h - ref) + p["hc_c2"] * (h - ref) ** 2


def simulate_sort(
    model: Model,
    inputs: SortInputs,
    demand: str,
    rep: int,
    seed: int,
    extra_techs: int = 0,
    extra_inductors: int = 0,
) -> dict:
    sort_index = SORTS.index(inputs.sort)
    # Separate random streams per asset keep scenarios paired (common random numbers).
    day_rng = np.random.default_rng([seed, rep, sort_index, 999])
    pool = inputs.days[inputs.days.peak == (demand == "peak")]
    day = pool.iloc[int(day_rng.integers(len(pool)))]
    volume = day.planned_packages * day_rng.normal(1, 0.025)
    techs = int(day.maintenance_hc) + extra_techs
    hc = day.induct_hc + extra_inductors

    env = simpy.Environment()
    crew = simpy.Resource(env, capacity=techs)
    units = {name: Unit(env) for name in [*LINES, "SORTER"]}
    log = {"stops": 0, "downtime": 0.0, "wait": 0.0}

    def asset_process(asset: Asset, rng: np.random.Generator):
        scale = np.array(
            [
                day.volume_ratio if c in JAM_RELATED else day.dust_multiplier if c == "PHOTO_EYE" else 1.0
                for c in asset.causes
            ]
        )
        rates = np.array(asset.rates) * scale
        total = rates.sum()
        if total <= 0:
            return
        cumulative = np.cumsum(rates) / total
        unit = units[asset.line]
        while True:
            yield env.timeout(rng.exponential() / total)
            if env.now >= SORT_MIN:
                return
            cause = asset.causes[int(np.searchsorted(cumulative, rng.random()))]
            mu, sd = model.hands_on[cause]
            hands_on = float(np.exp(rng.normal(mu, sd)))
            failed_at = env.now
            unit.stop()
            yield env.timeout(hands_on * model.response / techs)  # response: shrinks with more techs
            with crew.request() as request:
                queued = env.now
                yield request
                log["wait"] += env.now - queued
                yield env.timeout(hands_on)
            unit.start()
            log["stops"] += 1
            log["downtime"] += env.now - failed_at

    down = np.zeros((SORT_MIN, len(units)))

    def monitor():
        """Record the share of each minute that every line and the sorter spent stopped."""
        previous = np.zeros(len(units))
        for minute in range(SORT_MIN):
            yield env.timeout(1)
            total = np.array([u.down_until_now() for u in units.values()])
            down[minute] = np.clip(total - previous, 0, 1)
            previous = total

    for i, asset in enumerate(inputs.assets):
        env.process(asset_process(asset, np.random.default_rng([seed, rep, sort_index, i])))
    env.process(monitor())
    env.run()  # runs past minute 300 only to finish repairs already open
    return {
        "arrivals": volume * (np.arange(SORT_MIN) < ARRIVAL_MIN) / ARRIVAL_MIN,
        "capacity": capacity_per_sort(model, inputs.sort, volume, hc) * inputs.pace_profile,
        "down": down,
        "downtime": log["downtime"],
        "stops": log["stops"],
        "tech_wait": log["wait"],
    }


def simulate_many(model, inputs, demand, reps, seed, **kwargs) -> dict:
    """Run the failure process for every replication and stack the results."""
    runs = [simulate_sort(model, inputs, demand, r, seed, **kwargs) for r in range(reps)]
    return {key: np.array([run[key] for run in runs]) for key in runs[0]}


def flow(trace: dict, factor: float, impact: float) -> tuple[np.ndarray, np.ndarray]:
    """Minute-by-minute package flow for all replications: (sorted, backlog at end of sort).

    Failures do not depend on queue length, so flow can be evaluated on the recorded stop traces.
    A fully stopped line loses `impact` of its capacity; a stopped sorter does the same to every line.
    """
    per_line = trace["capacity"] * factor / len(LINES)  # (replication, minute)
    queue = np.zeros((len(per_line), len(LINES)))
    done_total = np.zeros(len(per_line))
    for minute in range(SORT_MIN):
        lost = impact * trace["down"][:, minute, :]
        queue += trace["arrivals"][:, minute][:, None] / len(LINES)
        done = np.minimum(queue, per_line[:, minute, None] * (1 - lost[:, :-1]) * (1 - lost[:, -1:]))
        queue -= done
        done_total += done.sum(axis=1)
    return done_total, queue.sum(axis=1)


def evaluate(model: Model, sort: str, trace: dict) -> pd.DataFrame:
    packages, backlog = flow(trace, model.calibration[sort], model.impact[sort])
    return pd.DataFrame(
        {
            "packages": packages,
            "backlog": backlog,
            "downtime": trace["downtime"],
            "stops": trace["stops"],
            "tech_wait": trace["tech_wait"],
        }
    )


def run(model, inputs, demand, reps, seed, **kwargs) -> pd.DataFrame:
    return evaluate(model, inputs.sort, simulate_many(model, inputs, demand, reps, seed, **kwargs))


def bisect(fn, target: float, low: float, high: float, steps: int) -> float:
    """Solve fn(x) = target for increasing fn; fail loudly if the answer is outside the bracket."""
    if not fn(low) <= target <= fn(high):
        raise ValueError(f"target {target:.1f} outside bracket [{fn(low):.1f}, {fn(high):.1f}]")
    for _ in range(steps):
        mid = (low + high) / 2
        low, high = (mid, high) if fn(mid) < target else (low, mid)
    return (low + high) / 2


def calibrate(model: Model, reps: int, seed: int) -> tuple[dict, dict]:
    """Two numbers per sort, fitted on typical days only (peak is held out):

    capacity factor -> simulated throughput equals the data;
    stop impact     -> marginal packages lost per downtime minute equals the regression coefficient.
    """
    target_loss = -model.regression["coef"]["downtime_min"]
    factors, impacts = {}, {}
    for sort, inputs in model.sorts.items():
        target = inputs.days.packages_sorted[~inputs.days.peak].mean()
        trace = simulate_many(model, inputs, "typical", reps, seed + 1)

        def factor_for(impact, trace=trace, target=target):
            return bisect(lambda f: flow(trace, f, impact)[0].mean(), target, 0.6, 1.8, 14)

        def loss_per_minute(impact, trace=trace, factor_for=factor_for):
            """Marginal cost at the operating point: make stops 5% worse and count the packages lost."""
            factor = factor_for(impact)
            lost = flow(trace, factor, impact)[0].mean() - flow(trace, factor, impact * 1.05)[0].mean()
            return lost / (0.05 * trace["downtime"].mean())

        impacts[sort] = bisect(loss_per_minute, target_loss, 0.05, 0.95, 9)
        factors[sort] = factor_for(impacts[sort])
    return factors, impacts


def validate(model: Model, reps: int, seed: int) -> list[dict]:
    rows = []
    for sort, inputs in model.sorts.items():
        for demand in ("typical", "peak"):
            sim = run(model, inputs, demand, reps, seed)
            data = inputs.days[inputs.days.peak == (demand == "peak")]
            for metric, observed, simulated in (
                ("packages sorted", data.packages_sorted.mean(), sim.packages.mean()),
                ("downtime minutes", data.downtime_min.mean(), sim.downtime.mean()),
            ):
                rows.append(
                    {
                        "sort": sort,
                        "demand": demand,
                        "metric": metric,
                        "data": float(observed),
                        "sim": float(simulated),
                        "error_pct": float(100 * (simulated / observed - 1)),
                        "calibrated_on_this": demand == "typical" and metric == "packages sorted",
                    }
                )
    return rows


# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------
SCENARIOS = {
    "baseline": "Today's condition",
    "A": "+1 maintenance tech on Night",
    "B": "Line 3 PM cadence on all lines",
    "C": "Replace Line 4 gearbox",
    "D": "+2 inductors on peak days",
}


def apply_pm(model: Model, inputs: SortInputs, effect: float) -> SortInputs:
    """Scale jam-related failure rates on every induction line that does not have the new cadence yet."""
    assets = []
    for a in inputs.assets:
        if a.line in LINES and a.line != model.changed_line:
            rates = tuple(
                r * (1 + effect) if c in JAM_RELATED else r for c, r in zip(a.causes, a.rates, strict=True)
            )
            a = replace(a, rates=rates)
        assets.append(a)
    return replace(inputs, assets=tuple(assets))


def scenario_runs(model: Model, states: dict, reps: int, seed: int) -> dict:
    out = {}
    for sort in SORTS:
        current = states["current"][sort]
        for demand in ("typical", "peak"):
            variants = {"baseline": (current, {})}
            if sort == "Night":
                variants["A"] = (current, {"extra_techs": 1})
            variants["B"] = (apply_pm(model, current, model.pm_effect), {})
            variants["B_low"] = (apply_pm(model, current, model.pm_effect_low), {})
            variants["C"] = (states["reset"][sort], {})
            if demand == "peak":
                variants["D"] = (current, {"extra_inductors": 2})
            for name, (inputs, kwargs) in variants.items():
                out[(sort, demand, name)] = run(model, inputs, demand, reps, seed, **kwargs)
    return out


def labor_hours(model: Model, extra: dict, sort: str, demand: str, scenario: str) -> float:
    hours = model.sorts[sort].total_hc[demand] * 5
    if scenario == "A":
        hours += 5
    if scenario in ("B", "B_low"):
        # one extra belt-tracking visit per week on five lines, spread over 28 sorts a week
        hours += 5 * extra["pm_visit_min"] / 60 / 28
    if scenario == "D":
        hours += 2 * 5
    return float(hours)


def mean_ci(x: pd.Series) -> dict:
    half = 1.96 * x.std(ddof=1) / np.sqrt(len(x))
    return {"mean": float(x.mean()), "low": float(x.mean() - half), "high": float(x.mean() + half)}


def summarize(model: Model, extra: dict, runs: dict) -> list[dict]:
    rows = []
    for (sort, demand, name), df in runs.items():
        base = runs[(sort, demand, "baseline")]
        row = {
            "sort": sort,
            "demand": demand,
            "scenario": name,
            "labor_hours": labor_hours(model, extra, sort, demand, name),
        }
        for metric in ("packages", "downtime", "backlog"):
            row[metric] = mean_ci(df[metric])
            row[f"delta_{metric}"] = mean_ci(df[metric] - base[metric])  # paired by replication
        rows.append(row)
    return rows


def ci_text(v: dict, signed: bool = False) -> str:
    fmt = "+,.0f" if signed else ",.0f"
    return f"{v['mean']:{fmt}} ({v['low']:{fmt}} to {v['high']:{fmt}})"


def write_markdown(results: dict, path: Path) -> None:
    rows = results["scenarios"]

    def table(demand: str) -> str:
        lines = [
            "| Scenario | Packages / sort | Downtime min | Backlog at end of sort | Labor hours |",
            "|---|---:|---:|---:|---:|",
        ]
        for r in rows:
            if r["sort"] == "Night" and r["demand"] == demand:
                lines.append(
                    f"| {r['scenario']}: {SCENARIOS[r['scenario']]} | {ci_text(r['packages'])} "
                    f"| {ci_text(r['downtime'])} | {ci_text(r['backlog'])} | {r['labor_hours']:,.1f} |"
                )
        return "\n".join(lines)

    def deltas() -> str:
        lines = [
            "| Scenario | Sort | Demand | Change in packages | Change in downtime min | Change in backlog |",
            "|---|---|---|---:|---:|---:|",
        ]
        for r in sorted(rows, key=lambda r: (r["scenario"], SORTS.index(r["sort"]), r["demand"])):
            if r["scenario"] != "baseline":
                lines.append(
                    f"| {r['scenario']} | {r['sort']} | {r['demand']} "
                    f"| {ci_text(r['delta_packages'], True)} | {ci_text(r['delta_downtime'], True)} "
                    f"| {ci_text(r['delta_backlog'], True)} |"
                )
        return "\n".join(lines)

    validation = "\n".join(
        f"| {v['sort']} | {v['demand']} | {v['metric']} | {v['data']:,.0f} | {v['sim']:,.0f} "
        f"| {v['error_pct']:+.1f}% | {'calibration target' if v['calibrated_on_this'] else 'check'} |"
        for v in results["validation"]
    )
    checks = [v for v in results["validation"] if not v["calibrated_on_this"]]
    worst = max(abs(v["error_pct"]) for v in checks)
    night = results["fit"]["night_mttr_by_techs"]
    night_text = ", ".join(f"{k} techs: {v['mttr']:.2f} min ({v['stops']:,} stops)" for k, v in night.items())
    path.write_text(f"""# Simulation scenarios

*Generated by `sim/sortline.py` ({results["reps"]} replications, seed {results["seed"]}). Synthetic data.*

## Model
- One sort at a time: 300 one-minute steps, six induction lines and one sorter, 42 assets.
- Each replication draws a real historical day (planned volume, inductors, techs on shift, dust conditions)
  from typical or peak days.
- Freight is staged ahead of the sort: the day's volume arrives evenly over the first {ARRIVAL_MIN} minutes
  (an assumption). Processing pace follows each sort's observed hourly induction profile.
- Each asset fails at a rate fitted per sort and cause. Jam-related stops scale with volume.
- Repair = response time that shrinks with more techs, then hands-on work by one tech from a limited pool.
  Fitted response factor: **{results["fit"]["response_alpha"]:.1f}** across sorts,
  **{results["fit"]["response_alpha_within_sort"]:.1f}** using only day-to-day staffing changes within a sort.
- Line capacity comes from the throughput regression, scaled by one capacity factor per sort
  ({", ".join(f"{k} {v:.2f}" for k, v in results["calibration"].items())}).
- A stopped line does not lose all of its capacity (zones, accumulation, recirculation absorb some). The
  **stop impact** share ({", ".join(f"{k} {v:.2f}" for k, v in results["impact"].items())}) is set so each
  downtime minute costs {results["packages_per_downtime_min"]:.1f} packages, as the regression found.

## Validation
Calibration uses typical days only: throughput (the target below) and the regression's downtime cost.
Rows marked "check" were not calibration targets, and peak days are held out of calibration.

| Sort | Demand | Metric | Data | Sim | Error | Role |
|---|---|---|---:|---:|---:|---|
{validation}

Largest error among checks: **{worst:.1f}%** (target: about 10%).

Failure rates and repair times are fitted on all days, so the downtime check confirms the model reproduces
the process; it is not an independent forecast.

## Night sort, typical day
Mean and 95% confidence interval across replications.

{table("typical")}

## Night sort, peak day

{table("peak")}

## Change against today's condition, every sort
Paired differences: each replication sees the same day and the same random numbers in both runs.

{deltas()}

## Reading these results
- The intervals measure simulation noise only. They do not include uncertainty in the fitted inputs.
- **A** assumes the link between techs on shift and repair time is causal.
  Night repair time by techs on shift: {night_text}.
- **B** assumes the {results["changed_line"]} effect ({results["pm_effect_pct"]:.0f}% jam-related stops)
  transfers to the other induction lines. The sorter is left unchanged.
- **B, weak transfer:** `results.json` also holds B at the low end of the measured interval
  ({results["pm_effect_low_pct"]:.0f}%). The memo uses it for the conservative case.
- **C** returns the {results["worst_line"]} gearbox and {results["worst_line"]} jam rate to their first-30-day
  levels. It does not count the risk of an outright gearbox failure.
- **D** moves along the fitted staffing curve, which flattens near
  {results["saturation_hc"]:.0f} inductors.
""")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reps", type=int, default=300)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--out", type=Path, default=HERE)
    args = parser.parse_args()
    if args.reps < 2:
        parser.error("--reps must be at least 2")
    started = time.time()
    model, extra = fit_model(
        os.environ.get("HUB_DB", "warehouse/hub.duckdb"), ROOT / "analysis" / "stats_results.json"
    )
    factors, impacts = calibrate(model, CALIBRATION_REPS, args.seed)
    model = replace(model, calibration=factors, impact=impacts)
    for sort in SORTS:
        print(f"  {sort:9s} capacity factor {factors[sort]:.3f}, stop impact {impacts[sort]:.3f}")
    validation = validate(model, args.reps, args.seed)
    for v in validation:
        print(f"  {v['sort']:9s} {v['demand']:8s} {v['metric']:17s} {v['error_pct']:+6.1f}%")
    runs = scenario_runs(model, extra.pop("states"), args.reps, args.seed)
    summary = summarize(model, extra, runs)
    results = {
        "reps": args.reps,
        "seed": args.seed,
        "calibration": model.calibration,
        "impact": model.impact,
        "packages_per_downtime_min": -model.regression["coef"]["downtime_min"],
        "fit": extra,
        "validation": validation,
        "scenarios": [r for r in summary if r["scenario"] != "B_low"],
        # B again, assuming only the weak end of the measured effect carries over (used by analysis/roi.py)
        "b_low_transfer": [r for r in summary if r["scenario"] == "B_low"],
        "pm_effect_pct": 100 * model.pm_effect,
        "pm_effect_low_pct": 100 * model.pm_effect_low,
        "changed_line": model.changed_line,
        "worst_line": model.worst_line,
        "saturation_hc": model.regression["saturation_hc"],
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    write_markdown(results, args.out / "SCENARIOS.md")
    print(f"done in {time.time() - started:.0f}s -> {args.out / 'SCENARIOS.md'}")


if __name__ == "__main__":
    main()
