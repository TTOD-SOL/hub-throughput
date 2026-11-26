"""Cost-justify scenarios A-D and write docs/RECOMMENDATION_MEMO.md.

Edit analysis/assumptions.csv and rerun:

    uv run python -m analysis.roi
"""

from __future__ import annotations

import json
import math
import os
from itertools import product
from pathlib import Path

import duckdb
import pandas as pd
from scipy.stats import norm

ROOT = Path(__file__).resolve().parent.parent
OPTIONS = {
    "A": "Add 1 maintenance tech on Night",
    "B": "Twice-weekly belt tracking on Lines 1, 2, 4, 5, 6",
    "C": "Replace the Line 4 gearbox",
    "D": "Add 2 inductors per sort on peak days",
}
SWING = 0.30


def load_assumptions(path: Path = ROOT / "analysis" / "assumptions.csv") -> pd.DataFrame:
    return pd.read_csv(path).set_index("key")


def annual_effects(scenarios: list[dict], operating_days: float, peak_days: float) -> dict:
    """Annualise paired per-sort changes: typical days and peak days weighted by how often they occur."""
    days = {"typical": operating_days - peak_days, "peak": peak_days}
    out = {o: {"packages": 0.0, "downtime": 0.0} for o in OPTIONS}
    for row in scenarios:
        if row["scenario"] in out:
            n = days[row["demand"]]
            out[row["scenario"]]["packages"] += n * -row["delta_backlog"]["mean"]
            out[row["scenario"]]["downtime"] += n * -row["delta_downtime"]["mean"]
    return out


def evaluate(a: dict, scenarios: list[dict]) -> dict[str, dict]:
    effects = annual_effects(scenarios, a["operating_days"], a["peak_days"])
    costs = {  # (one-time, recurring per year)
        "A": (a["tech_onboarding"], a["tech_rate"] * a["tech_paid_hours"] * a["operating_days"]),
        "B": (
            a["pm_setup"],
            a["pm_parts"] + a["tech_rate"] * 5 * (a["pm_visit_min"] / 60) * a["operating_days"] / 7,
        ),
        "C": (a["gearbox_parts"] + a["gearbox_labor_hours"] * a["tech_rate"], 0.0),
        "D": (0.0, 2 * 4 * a["inductor_paid_hours"] * a["handler_rate"] * a["peak_days"]),
    }
    results = {}
    for option, effect in effects.items():
        packages = effect["packages"] * a["effect_multiplier"]
        minutes = effect["downtime"] * a["effect_multiplier"]
        late = packages * a["late_package_cost"]
        idle = minutes * a["idle_handlers"] * a["handler_rate"] / 60
        benefit = late + idle
        one_time, recurring = costs[option]
        cash = benefit - recurring
        spend = one_time + recurring
        results[option] = {
            "packages_per_year": packages,
            "downtime_min_per_year": minutes,
            "benefit_late": late,
            "benefit_idle_labor": idle,
            "benefit": benefit,
            "one_time": one_time,
            "recurring": recurring,
            "first_year_cost": spend,
            "first_year_net": benefit - spend,
            "roi": (benefit - spend) / spend,
            "payback_months": (12 * one_time / cash) if cash > 0 else None,
            "breakeven_late_cost": max(0.0, (spend - idle) / packages) if packages > 0 else None,
        }
    credited = results["C"]
    life = a["gearbox_life_years"]
    credited["multi_year_net"] = credited["benefit"] * life - credited["first_year_cost"]
    return results


def best(results: dict, metric: str) -> str:
    return max(results, key=lambda o: results[o][metric])


def sensitivity(assumptions: pd.DataFrame, base_values: dict, scenarios: list[dict]) -> dict:
    keys = list(assumptions.index[assumptions.vary_in_sensitivity == "yes"])
    one_at_a_time = []
    for key in keys:
        for factor in (1 - SWING, 1 + SWING):
            res = evaluate({**base_values, key: base_values[key] * factor}, scenarios)
            one_at_a_time.append(
                {
                    "key": key,
                    "factor": factor,
                    "best_net": best(res, "first_year_net"),
                    "best_roi": best(res, "roi"),
                    "net": {o: r["first_year_net"] for o, r in res.items()},
                }
            )
    wins_net = dict.fromkeys(OPTIONS, 0)
    wins_roi = dict.fromkeys(OPTIONS, 0)
    positive = dict.fromkeys(OPTIONS, 0)
    low = dict.fromkeys(OPTIONS, math.inf)
    high = dict.fromkeys(OPTIONS, -math.inf)
    corners = 0
    for factors in product((1 - SWING, 1 + SWING), repeat=len(keys)):
        values = {**base_values, **{k: base_values[k] * f for k, f in zip(keys, factors, strict=True)}}
        res = evaluate(values, scenarios)
        corners += 1
        wins_net[best(res, "first_year_net")] += 1
        wins_roi[best(res, "roi")] += 1
        for option, r in res.items():
            positive[option] += r["first_year_net"] > 0
            low[option] = min(low[option], r["first_year_net"])
            high[option] = max(high[option], r["first_year_net"])
    return {
        "keys": keys,
        "one_at_a_time": one_at_a_time,
        "corners": corners,
        "share_best_net": {o: wins_net[o] / corners for o in OPTIONS},
        "share_best_roi": {o: wins_roi[o] / corners for o in OPTIONS},
        "share_positive": {o: positive[o] / corners for o in OPTIONS},
        "net_low": low,
        "net_high": high,
    }


def conservative_b(assumptions: pd.DataFrame, base_values: dict, sim: dict, base: dict) -> dict:
    """Option B if the Line 3 result carries over weakly, alone and with every cost assumption against it."""
    weak = [{**r, "scenario": "B"} for r in sim["b_low_transfer"]]
    at_base_costs = evaluate(base_values, weak)["B"]
    # effect_multiplier stays at 1: the weak-transfer simulation already covers effect uncertainty
    keys = [
        k for k in assumptions.index[assumptions.vary_in_sensitivity == "yes"] if k != "effect_multiplier"
    ]
    adverse = None
    for factors in product((1 - SWING, 1 + SWING), repeat=len(keys)):
        values = {**base_values, **{k: base_values[k] * f for k, f in zip(keys, factors, strict=True)}}
        r = evaluate(values, weak)["B"]
        if adverse is None or r["roi"] < adverse["roi"]:
            adverse = r
    return {
        "effect_low_pct": sim["pm_effect_low_pct"],
        "weak_transfer": at_base_costs,
        "weak_transfer_adverse_costs": adverse,
        "no_transfer_net": -base["first_year_cost"],
        # share of the simulated benefit needed to cover year-one cost (assumes benefit scales linearly)
        "breakeven_share_of_benefit": base["first_year_cost"] / base["benefit"],
    }


def sample_size(sd: float, delta: float, alpha: float = 0.05, power: float = 0.8) -> int:
    """Observations per group to detect a difference in means of `delta` (two-sided)."""
    z = norm.ppf(1 - alpha / 2) + norm.ppf(power)
    return math.ceil(2 * (z * sd / delta) ** 2)


def measurement_plan(con, sim: dict, stats: dict) -> dict:
    jam = con.execute(
        "select sort_date, line, sum(jam_related_downtime_min) as m from fct_throughput_daily group by all"
    ).df()
    wide = jam.pivot(index="sort_date", columns="line", values="m")
    pre = wide[wide.index < pd.Timestamp(stats["intervention"]["change_date"])]
    gap = pre[["L1", "L5"]].mean(axis=1) - pre[["L2", "L6"]].mean(axis=1)
    level = float(pre[["L1", "L2", "L5", "L6"]].to_numpy().mean())
    pm_delta = level * abs(sim["pm_effect_pct"]) / 100
    night = con.execute(
        """select sort_date, avg(duration_min) as mttr from fct_downtime
           where is_failure and sort_name = 'Night' group by 1"""
    ).df()
    base = next(
        r for r in sim["scenarios"] if (r["sort"], r["demand"], r["scenario"]) == ("Night", "typical", "A")
    )
    cut = -base["delta_downtime"]["mean"] / (base["downtime"]["mean"] - base["delta_downtime"]["mean"])
    return {
        "pm_days_per_period": sample_size(float(gap.std()), pm_delta),
        "pm_detectable_min": pm_delta,
        "night_nights_per_arm": sample_size(float(night.mttr.std()), cut * float(night.mttr.mean())),
        "night_expected_cut_pct": 100 * cut,
        "night_mttr": float(night.mttr.mean()),
    }


def money(x: float) -> str:
    return f"-${abs(x):,.0f}" if x < 0 else f"${x:,.0f}"


def payback(r: dict) -> str:
    if r["payback_months"] is None:
        return "never"
    if r["one_time"] == 0:
        return "no upfront cost"
    return "under 1 month" if r["payback_months"] < 1 else f"{r['payback_months']:.1f} months"


def verdict(option: str, r: dict, sens: dict) -> str:
    if r["first_year_net"] <= 0:
        return "Do not fund"
    if sens["share_positive"][option] < 1:
        return "Pilot first"
    return "Do now" if r["first_year_cost"] < 50_000 else "Trial, then fund"


def memo(results, sens, plan, assumptions, headline, stats, sim, cons) -> str:
    verdicts = {o: verdict(o, r, sens) for o, r in results.items()}
    top_roi, top_net = best(results, "roi"), best(results, "first_year_net")
    n = sens["corners"]
    option_rows = "\n".join(
        f"| **{o}** {OPTIONS[o]} | {money(r['first_year_cost'])} | {r['packages_per_year']:,.0f} "
        f"| {money(r['benefit'])} | {money(r['first_year_net'])} | {r['roi']:.1f}x | {payback(r)} "
        f"| {verdicts[o]} |"
        for o, r in results.items()
    )
    assumption_rows = "\n".join(
        f"| {a.label} | {a.value:,.2f} | {a.unit} |".replace(".00 |", " |") for a in assumptions.itertuples()
    )
    sens_rows = "\n".join(
        f"| {o} | {money(results[o]['first_year_net'])} | {money(sens['net_low'][o])} "
        f"| {money(sens['net_high'][o])} | {100 * sens['share_positive'][o]:.0f}% "
        f"| {100 * sens['share_best_net'][o]:.0f}% | {100 * sens['share_best_roi'][o]:.0f}% "
        f"| ${results[o]['breakeven_late_cost']:.2f} |"
        for o in OPTIONS
    )
    flips = sorted(
        {
            assumptions.label[t["key"]]
            for t in sens["one_at_a_time"]
            if t["best_net"] != top_net or t["best_roi"] != top_roi
        }
    )
    flip_text = (
        "No single assumption moved 30% changes which option ranks first."
        if not flips
        else "Moving these alone by 30% changes a first-place ranking: " + "; ".join(flips) + "."
    )
    do_now = [o for o, v in verdicts.items() if v == "Do now"]
    trial = [o for o, v in verdicts.items() if v in ("Trial, then fund", "Pilot first")]
    reject = [o for o, v in verdicts.items() if v == "Do not fund"]
    steps = []
    if do_now:
        steps.append(
            "**Fund now: "
            + " and ".join(f"{o} ({OPTIONS[o].lower()})" for o in do_now)
            + f".** Combined first-year cost about "
            f"{money(sum(results[o]['first_year_cost'] for o in do_now))}. "
            + (
                f"Start B on two lines as a measured rollout; its conservative-case ROI is "
                f"{cons['weak_transfer']['roi']:.1f}x (see below). "
                if "B" in do_now
                else ""
            )
            + (
                "Confirm the gearbox diagnosis (oil sample, vibration, temperature) before ordering parts."
                if "C" in do_now
                else ""
            )
        )
    for o in trial:
        r = results[o]
        steps.append(
            f"**Then trial {o} ({OPTIONS[o].lower()}).** It "
            + ("has the largest net value" if o == top_net else "has a positive net value")
            + f" ({money(r['first_year_net'])} in year one) but costs "
            f"{money(r['first_year_cost'])} and rests on a staffing-to-repair-time link seen in "
            "observational data. Randomise it before hiring: cover the extra position with overtime on "
            "randomly chosen nights."
        )
    for o in reject:
        r = results[o]
        steps.append(
            f"**Do not fund {o}.** It costs {money(r['first_year_cost'])} a year and returns "
            f"{money(r['benefit'])}. Peak staffing already sits near the flat part of the curve."
        )
    numbered = "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))
    b, weak, adverse = results["B"], cons["weak_transfer"], cons["weak_transfer_adverse_costs"]
    b_cases = "\n".join(
        f"| {label} | {money(r['benefit'])} | {money(r['first_year_cost'])} "
        f"| {money(r['first_year_net'])} | {r['roi']:.1f}x |"
        for label, r in (
            (f"As simulated: {abs(sim['pm_effect_pct']):.0f}% effect carries over", b),
            (f"Conservative: only {abs(cons['effect_low_pct']):.0f}% carries over", weak),
            ("Conservative, and costs and values 30% against us", adverse),
        )
    )
    i, t, m = stats["intervention"], stats["trend"], stats["mttr"]
    line4 = t["by_line"][t["worst_line"]]
    return f"""# Memo: where to spend the next maintenance dollar

- **To:** Hub Operations Manager
- **From:** Maintenance / Business Intelligence
- **Re:** Downtime options for the sort operation

*Synthetic data from a generic parcel sort hub. All dollar figures rest on the assumptions listed below.
Generated by `analysis/roi.py`.*

## The problem
Over {headline["days"]} days we averaged **{headline["downtime_per_day"]:,.0f} minutes of unplanned equipment
stops per day** and left **{headline["unsorted_per_day"]:,.0f} packages a day** short of plan
({headline["attainment"]:.1f}% plan attainment). Each stop minute costs about
{-stats["regression"]["coef"]["downtime_min"]:.0f} packages. Three things stand out: **Night repairs run
{100 * (m["night_day_ratio"] - 1):.0f}% longer** than Day; **the {t["worst_line"]} jam rate has
climbed to {line4["end_to_start_ratio"]:.1f} times** its starting level and is outside control limits;
and the extra belt tracking visit on **{i["line"]} cut its jam-related downtime
{abs(i["did_pct"]):.0f}%** compared with lines that did not change.

## Options
| Option | Year-1 cost | Packages recovered / yr | Benefit / yr | Year-1 net | ROI | Payback | Call |
|---|---:|---:|---:|---:|---:|---|---|
{option_rows}

Benefit = fewer packages left unsorted x cost per package, plus handler time no longer idled by stops.
Packages and minutes come from the simulation ({sim["reps"]} runs per case). ROI = (benefit - year-1 cost) /
year-1 cost. **Do not add the options together:** they relieve the same constraint, so the combined gain will
be smaller than the sum. C counts one year only; over {assumptions.value["gearbox_life_years"]:.0f} years it
would be worth about {money(results["C"]["multi_year_net"])} if the gain held.

## Recommendation
{numbered}

**{top_roi} returns the most per dollar. {top_net} returns the most dollars.**

## Read this before quoting Option B's ROI
**B's {b["roi"]:.1f}x depends on the {i["line"]} result carrying over to the other lines.** It was measured on
one line only. Lines that differ in belts, load or condition may respond less, or not at all.

| Option B case | Benefit / yr | Year-1 cost | Year-1 net | ROI |
|---|---:|---:|---:|---:|
{b_cases}

**Quote {weak["roi"]:.1f}x, not {b["roi"]:.1f}x, until other lines have their own results.**
The conservative case reruns the simulation at the weak end of {i["line"]}'s 95% interval
({abs(i["did_pct_ci"][1]):.0f}% to {abs(i["did_pct_ci"][0]):.0f}%). That interval does not bound another
line's response: if nothing carries over, B loses its {money(b["first_year_cost"])}. It breaks even if about
{100 * cons["breakeven_share_of_benefit"]:.1f}% of the simulated benefit appears (assuming proportional
scaling).

## Assumptions (edit `analysis/assumptions.csv`, rerun)
| Assumption | Value | Unit |
|---|---:|---|
{assumption_rows}
| Belt tracking visit length (from the PM log) | {sim["fit"]["pm_visit_min"]:.0f} | minutes |

## If the assumptions are 30% off
All {n:,} combinations of every varied assumption at -30% and +30%, including the simulated benefit itself:

| Option | Base net | Worst net | Best net | Still pays | Ranks 1st on net | Ranks 1st on ROI \
| Break-even $/package |
|---|---:|---:|---:|---:|---:|---:|---:|
{sens_rows}

{flip_text} Break-even is the cost per unsorted package at which year-one net is zero
($0.00 means the idle-labor saving alone covers the cost).

## Risks
- **Causation (A):** short-staffed shifts and slow repairs move together in the data; that is not proof.
- **Diagnosis (C):** rising jams point at the {t["worst_line"]} gearbox but do not confirm it. The model also
  ignores the cost of an unplanned failure, which would favour acting sooner.
- **Capacity of the crew (B):** the added visits need a protected slot between sorts or they will be skipped.
- **Model:** scenario intervals cover random variation only, not errors in the model's assumptions.

## How we will know it worked
- **B, staged rollout:** start Lines 1 and 5; keep Lines 2 and 6 unchanged as controls. Measure jam-related
  minutes per line per day with difference-in-differences. About **{plan["pm_days_per_period"]} days before
  and {plan["pm_days_per_period"]} after** gives 80% power to detect a
  {plan["pm_detectable_min"]:.0f} min/day change per line. Then extend to the rest.
- **C:** keep the {t["worst_line"]} u-chart running. Success = 30 days with no points above the old baseline
  limit and no run of 8 above the mean. Compare against the other lines over the same days.
- **A:** randomise nights to 3 or 4 techs, in blocks by week. Primary measure: average repair time per
  night (now {plan["night_mttr"]:.1f} min; expected cut {plan["night_expected_cut_pct"]:.0f}%). About
  **{plan["night_nights_per_arm"]} nights per arm** for 80% power. Also track unsorted packages.
- **Guardrails for all three:** missort rate, PM completion rate, overtime hours, recordable safety events.
- **Avoid peak season** for the start of any test, or keep concurrent controls: volume alone moved jam
  downtime in this data.
"""


def main() -> None:
    assumptions = load_assumptions()
    sim = json.loads((ROOT / "sim" / "results.json").read_text())
    stats = json.loads((ROOT / "analysis" / "stats_results.json").read_text())
    values = {**assumptions.value.to_dict(), "pm_visit_min": sim["fit"]["pm_visit_min"]}
    results = evaluate(values, sim["scenarios"])
    sens = sensitivity(assumptions, values, sim["scenarios"])
    con = duckdb.connect(
        os.environ.get("HUB_DB", "warehouse/hub.duckdb"), read_only=True, config={"threads": 1}
    )
    plan = measurement_plan(con, sim, stats)
    headline = (
        con.execute(
            """select count(distinct sort_date) as days,
                  sum(downtime_min) / count(distinct sort_date) as downtime_per_day,
                  sum(planned_packages - packages_sorted) / count(distinct sort_date) as unsorted_per_day,
                  100.0 * sum(packages_sorted) / sum(planned_packages) as attainment
           from mart_sort_kpis"""
        )
        .df()
        .iloc[0]
        .to_dict()
    )
    headline["days"] = int(headline["days"])
    cons = conservative_b(assumptions, values, sim, results["B"])
    (ROOT / "docs" / "RECOMMENDATION_MEMO.md").write_text(
        memo(results, sens, plan, assumptions, headline, stats, sim, cons)
    )
    payload = {
        "headline": headline,
        "options": {o: {"name": OPTIONS[o], "verdict": verdict(o, r, sens), **r} for o, r in results.items()},
        "sensitivity": sens,
        "measurement_plan": plan,
        "b_conservative": cons,
    }
    (ROOT / "analysis" / "roi_results.json").write_text(json.dumps(payload, indent=2, default=float) + "\n")
    for o, r in results.items():
        print(
            f"{o}: benefit {money(r['benefit']):>10s}  cost {money(r['first_year_cost']):>9s}  "
            f"net {money(r['first_year_net']):>10s}  roi {r['roi']:6.1f}x  {payback(r):16s} "
            f"{verdict(o, r, sens):17s} positive {sens['share_positive'][o]:.0%}  "
            f"1st net {sens['share_best_net'][o]:.0%}  1st roi {sens['share_best_roi'][o]:.0%}"
        )
    print(plan)
    for key in ("weak_transfer", "weak_transfer_adverse_costs"):
        print(f"B {key}: net {money(cons[key]['first_year_net'])}  roi {cons[key]['roi']:.1f}x")


if __name__ == "__main__":
    main()
