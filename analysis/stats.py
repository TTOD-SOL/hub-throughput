"""Statistical analysis of the warehouse marts.

Writes analysis/STATS_REPORT.md, analysis/stats_results.json and PNG charts in analysis/img/.
Reads only the DuckDB warehouse; it never looks at the generator or its ground truth.

    uv run python -m analysis.stats
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import duckdb
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import statsmodels.api as sm
import statsmodels.formula.api as smf
from scipy import stats
from statsmodels.stats.diagnostic import het_breuschpagan
from statsmodels.stats.multicomp import pairwise_tukeyhsd
from statsmodels.stats.oneway import anova_oneway
from statsmodels.stats.outliers_influence import variance_inflation_factor
from statsmodels.stats.stattools import durbin_watson

from analysis import style

HERE = Path(__file__).parent
IMG = HERE / "img"
HC_REF = 24  # typical induct staffing, used to center the quadratic
SORT_HOURS = 5
RNG_SEED = 7
N_BOOT = 4000


def load() -> dict[str, pd.DataFrame]:
    con = duckdb.connect(
        os.environ.get("HUB_DB", "warehouse/hub.duckdb"), read_only=True, config={"threads": 1}
    )
    queries = {
        "downtime": "select * from fct_downtime where is_failure order by event_id",
        "sorts": "select * from mart_sort_kpis order by sort_date, sort_name",
        "lines": """
            select sort_date, day_index, line,
                   sum(packages_inducted) as packages_inducted, sum(jams) as jams,
                   sum(jam_related_downtime_min) as jam_min, sum(downtime_min) as downtime_min
            from fct_throughput_daily group by all order by line, sort_date""",
        "pareto": "select * from mart_pareto_causes order by rank_by_minutes",
        "pm": "select * from stg_pm_log order by asset_id, pm_date",
        "env": "select * from stg_env_daily order by sort_date",
        "equipment": "select * from mart_equipment_reliability order by asset_id",
    }
    return {name: con.execute(sql).df() for name, sql in queries.items()}


def fmt_p(p: float) -> str:
    return "p < 0.001" if p < 0.001 else f"p = {p:.3f}"


def save(fig, name: str) -> None:
    fig.savefig(IMG / name)
    plt.close(fig)


# ---------------------------------------------------------------------------
# 1. MTTR by sort
# ---------------------------------------------------------------------------
def analyze_mttr(d: dict) -> tuple[dict, str]:
    df = d["downtime"][["sort_name", "sort_date", "duration_min", "maintenance_hc"]].copy()
    df["log_min"] = np.log(df.duration_min)
    groups = [df.loc[df.sort_name == s, "duration_min"].to_numpy() for s in style.SORT_ORDER]
    log_groups = [df.loc[df.sort_name == s, "log_min"].to_numpy() for s in style.SORT_ORDER]

    raw_fit = smf.ols("duration_min ~ C(sort_name)", df).fit()
    log_fit = smf.ols("log_min ~ C(sort_name)", df).fit()
    anova = sm.stats.anova_lm(raw_fit, typ=2)
    f_classic, p_classic = anova.F.iloc[0], anova["PR(>F)"].iloc[0]
    eta_sq = anova.sum_sq.iloc[0] / anova.sum_sq.sum()

    checks = {
        "raw_residual_skew": float(stats.skew(raw_fit.resid)),
        "log_residual_skew": float(stats.skew(log_fit.resid)),
        "raw_normality_p": float(stats.normaltest(raw_fit.resid).pvalue),
        "log_normality_p": float(stats.normaltest(log_fit.resid).pvalue),
        "levene_p": float(stats.levene(*groups, center="median").pvalue),
        "log_levene_p": float(stats.levene(*log_groups, center="median").pvalue),
    }
    assumptions_ok = checks["raw_normality_p"] > 0.05 and checks["levene_p"] > 0.05
    welch = anova_oneway(groups, use_var="unequal")
    kruskal = stats.kruskal(*groups)

    tukey = pairwise_tukeyhsd(df.log_min, df.sort_name, alpha=0.05)
    pairs = []
    names = list(tukey.groupsunique)
    idx = 0
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            low, high = tukey.confint[idx]
            pairs.append(
                {
                    "a": str(a),
                    "b": str(b),
                    "ratio_b_over_a": float(np.exp(tukey.meandiffs[idx])),
                    "ci_low": float(np.exp(low)),
                    "ci_high": float(np.exp(high)),
                    "p_adj": float(tukey.pvalues[idx]),
                    "significant": bool(tukey.reject[idx]),
                }
            )
            idx += 1

    summary = df.groupby("sort_name").agg(
        events=("duration_min", "size"),
        mttr=("duration_min", "mean"),
        median=("duration_min", "median"),
        techs=("maintenance_hc", "mean"),
    )
    summary = summary.loc[summary.mttr.sort_values(ascending=False).index]
    longest = summary.index[0]

    rng = np.random.default_rng(RNG_SEED)
    # resample whole shifts: events inside one sort share a crew and are not independent
    shift = df.groupby(["sort_name", "sort_date"]).duration_min.agg(["sum", "count"])
    night, day = shift.loc["Night"].to_numpy(), shift.loc["Day"].to_numpy()
    ratios = []
    for _ in range(N_BOOT):
        n = night[rng.integers(0, len(night), len(night))].sum(axis=0)
        m = day[rng.integers(0, len(day), len(day))].sum(axis=0)
        ratios.append((n[0] / n[1]) / (m[0] / m[1]))
    ratio = float(summary.mttr["Night"] / summary.mttr["Day"])
    ratio_ci = [float(x) for x in np.percentile(ratios, [2.5, 97.5])]

    shift_means = df.groupby(["sort_name", "sort_date"]).duration_min.mean().reset_index()
    shift_welch = anova_oneway(
        [shift_means.loc[shift_means.sort_name == s, "duration_min"] for s in style.SORT_ORDER],
        use_var="unequal",
    )

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11, 4.2), gridspec_kw={"width_ratios": [1.4, 1]})
    order = style.SORT_ORDER
    means = summary.mttr.loc[order]
    sems = df.groupby("sort_name").duration_min.sem().loc[order] * 1.96
    bars = ax1.bar(
        order,
        means,
        yerr=sems,
        width=0.6,
        color=[style.BLUE if s == longest else style.MUTED for s in order],
        error_kw={"ecolor": style.INK_SOFT, "capsize": 3},
    )
    for bar, s in zip(bars, order, strict=True):
        ax1.text(
            bar.get_x() + bar.get_width() / 2,
            0.25,
            f"{means[s]:.1f} min\n{summary.techs[s]:.1f} techs",
            ha="center",
            va="bottom",
            fontsize=9,
        )
    ax1.set_title("Mean repair time by sort (95% CI)")
    ax1.set_ylabel("minutes per stop")
    ax1.grid(axis="x", visible=False)
    sm.qqplot(
        log_fit.resid, line="s", ax=ax2, markersize=2, markerfacecolor=style.BLUE, markeredgecolor=style.BLUE
    )
    ax2.set_title("Q-Q plot, log-scale residuals")
    save(fig, "01_mttr_by_sort.png")

    result = {
        "longest_sort": str(longest),
        "mttr_by_sort": {k: float(v) for k, v in summary.mttr.items()},
        "night_day_ratio": ratio,
        "night_day_ratio_ci": ratio_ci,
        "welch_f": float(welch.statistic),
        "welch_p": float(welch.pvalue),
        "kruskal_h": float(kruskal.statistic),
        "kruskal_p": float(kruskal.pvalue),
        "shift_level_welch_p": float(shift_welch.pvalue),
        "eta_squared": float(eta_sq),
        "assumptions_met": bool(assumptions_ok),
        "checks": checks,
        "tukey_log": pairs,
    }

    table = "\n".join(
        f"| {s} | {int(r.events):,} | {r.mttr:.2f} | {r['median']:.2f} | {r.techs:.2f} |"
        for s, r in summary.iterrows()
    )
    tukey_rows = "\n".join(
        f"| {p['b']} vs {p['a']} | {p['ratio_b_over_a']:.2f} | {p['ci_low']:.2f} to {p['ci_high']:.2f} "
        f"| {fmt_p(p['p_adj'])} | {'yes' if p['significant'] else 'no'} |"
        for p in pairs
    )
    night_pairs = [p for p in pairs if "Night" in (p["a"], p["b"])]
    md = f"""## 1. Do repairs take longer on some sorts? (ANOVA)

**Business question.** Is mean time to repair (MTTR) different across the four sorts, and by how much?

**Method.** One-way ANOVA on unplanned stop duration by sort, followed by assumption checks. If they fail,
use Welch ANOVA and Kruskal-Wallis, with Tukey HSD post-hoc on log duration.

| Sort | Stops | Mean min | Median min | Techs on shift |
|---|---:|---:|---:|---:|
{table}

**Assumption checks.**
- Normality of residuals: **{"passes" if checks["raw_normality_p"] > 0.05 else "fails"}** on raw minutes
  (skew {checks["raw_residual_skew"]:.2f}, D'Agostino {fmt_p(checks["raw_normality_p"])}).
  On log minutes the skew drops to {checks["log_residual_skew"]:.2f}.
  With this many events the formal test flags very small departures, so read the Q-Q plot too.
- Equal variance (Levene, median-centred): **{"passes" if checks["levene_p"] > 0.05 else "fails"}**
  on raw minutes ({fmt_p(checks["levene_p"])}); on log minutes {fmt_p(checks["log_levene_p"])}.

**Result.**
- Classic ANOVA, shown for reference: F = {f_classic:.1f}, {fmt_p(p_classic)}.
- **Welch ANOVA: F = {welch.statistic:.1f}, {fmt_p(welch.pvalue)}.**
  Kruskal-Wallis: H = {kruskal.statistic:.1f}, {fmt_p(kruskal.pvalue)}.
- Stops within one shift share a crew, so I re-ran Welch on one average per sort per day
  (n = {len(shift_means)}): {fmt_p(shift_welch.pvalue)}.
- Effect size: eta squared = {eta_sq:.3f}. Sort explains a small share of the spread between *individual*
  stops (a jam is a jam), but it shifts the whole distribution.

**Tukey HSD on log duration** (ratio = typical stop length of the first sort divided by the second):

| Comparison | Ratio | 95% CI | Adjusted p | Significant |
|---|---:|---|---|---|
{tukey_rows}

![MTTR by sort](img/01_mttr_by_sort.png)

**What it means for operations.** {longest} sort is the slowest to recover:
**Night repairs average {100 * (ratio - 1):.0f}% longer than Day**
(95% CI {100 * (ratio_ci[0] - 1):.0f}% to {100 * (ratio_ci[1] - 1):.0f}%, resampling whole shifts), and
Night differs significantly from {sum(p["significant"] for p in night_pairs)} of the 3 other sorts.
Night also runs the fewest maintenance techs ({summary.techs["Night"]:.1f} against
{summary.techs["Day"]:.1f} on Day). That pattern fits slower response, but this is observational data: it
does not prove headcount is the cause. The simulation prices the staffing option under that assumption.
"""
    return result, md


# ---------------------------------------------------------------------------
# 2. Throughput regression
# ---------------------------------------------------------------------------
def analyze_regression(d: dict) -> tuple[dict, str]:
    df = d["sorts"].copy()
    df["hc_c"] = df.induct_hc - HC_REF
    df["hc_c2"] = df.hc_c**2
    formula = "packages_sorted ~ planned_packages + hc_c + hc_c2 + downtime_min + C(sort_name)"
    fit = smf.ols(formula, df).fit(cov_type="HC3")
    ci = fit.conf_int()
    b1, b2 = fit.params["hc_c"], fit.params["hc_c2"]
    vertex = HC_REF - b1 / (2 * b2)

    rng = np.random.default_rng(RNG_SEED)
    cov = fit.cov_params().loc[["hc_c", "hc_c2"], ["hc_c", "hc_c2"]]
    draws = rng.multivariate_normal([b1, b2], cov, 20_000)
    vertices = HC_REF - draws[:, 0] / (2 * draws[:, 1])
    vertex_ci = [float(x) for x in np.percentile(vertices[draws[:, 1] < 0], [2.5, 97.5])]

    def marginal(h: float) -> float:
        """Extra packages per sort from adding the next inductor when h are on."""
        return b1 + 2 * b2 * (h - HC_REF)

    contrast = np.zeros(len(fit.params))
    contrast[fit.params.index.get_loc("hc_c")] = 1
    marg = fit.t_test(contrast)
    marg_ci = [float(x) for x in marg.conf_int()[0]]

    x = pd.DataFrame(fit.model.exog, columns=fit.model.exog_names)
    vif = {c: float(variance_inflation_factor(x.values, i)) for i, c in enumerate(x.columns) if i > 0}
    bp_p = float(het_breuschpagan(fit.resid, fit.model.exog)[1])
    dw = float(durbin_watson(fit.resid))
    norm_p = float(stats.normaltest(fit.resid).pvalue)
    linear = smf.ols(formula.replace(" + hc_c2", ""), df).fit()
    full_plain = smf.ols(formula, df).fit()
    quad_p = float(full_plain.compare_f_test(linear)[1])

    fig, axes = plt.subplots(1, 3, figsize=(13, 3.9))
    axes[0].scatter(fit.fittedvalues, fit.resid, s=10, color=style.BLUE, alpha=0.6)
    axes[0].axhline(0, color=style.INK_SOFT, linewidth=1)
    axes[0].set(title="Residuals vs fitted", xlabel="fitted packages per sort", ylabel="residual")
    sm.qqplot(
        fit.resid, line="s", ax=axes[1], markersize=3, markerfacecolor=style.BLUE, markeredgecolor=style.BLUE
    )
    axes[1].set_title("Q-Q plot of residuals")
    h = np.linspace(df.induct_hc.min(), df.induct_hc.max(), 100)
    gain = (b1 * (h - HC_REF) + b2 * (h - HC_REF) ** 2) / SORT_HOURS
    axes[2].plot(h, gain, color=style.BLUE)
    axes[2].axvline(HC_REF, color=style.MUTED, linestyle="--", linewidth=1)
    axes[2].set(
        title="Induct staffing curve",
        xlabel="inductors on the sort",
        ylabel=f"packages per hour vs {HC_REF} inductors",
    )
    fig.tight_layout()
    save(fig, "02_regression_diagnostics.png")

    terms = {
        "planned_packages": "Planned packages (per package)",
        "hc_c": f"Inductors, slope at {HC_REF}",
        "hc_c2": "Inductors squared",
        "downtime_min": "Unplanned downtime (per minute)",
    }
    result = {
        "n": int(fit.nobs),
        "r_squared": float(fit.rsquared),
        "adj_r_squared": float(fit.rsquared_adj),
        "coef": {k: float(fit.params[k]) for k in terms},
        "ci": {k: [float(ci.loc[k, 0]), float(ci.loc[k, 1])] for k in terms},
        "all_params": {k: float(v) for k, v in fit.params.items()},
        "marginal_per_sort_at_ref": float(marginal(HC_REF)),
        "marginal_per_hour_at_ref": float(marginal(HC_REF) / SORT_HOURS),
        "marginal_per_hour_ci": [v / SORT_HOURS for v in marg_ci],
        "saturation_hc": float(vertex),
        "saturation_hc_ci": vertex_ci,
        "observed_hc_range": [int(df.induct_hc.min()), int(df.induct_hc.max())],
        "hc_ref": HC_REF,
        "vif": vif,
        "breusch_pagan_p": bp_p,
        "durbin_watson": dw,
        "residual_normality_p": norm_p,
        "quadratic_term_p": quad_p,
        "residual_sd": float(np.std(fit.resid, ddof=len(fit.params))),
    }
    coef_rows = "\n".join(
        f"| {label} | {fit.params[k]:,.3f} | {ci.loc[k, 0]:,.3f} to {ci.loc[k, 1]:,.3f} "
        f"| {fmt_p(fit.pvalues[k])} |"
        for k, label in terms.items()
    )
    vif_rows = ", ".join(f"{k.replace('C(sort_name)', '')} {v:.1f}" for k, v in vif.items())
    md = f"""## 2. What drives sort throughput? (multiple regression)

**Business question.** How much throughput do we get from volume, induct staffing and uptime, and where
does adding inductors stop paying?

**Method.** OLS on one row per date and sort (n = {int(fit.nobs)}):
`packages_sorted ~ planned_packages + induct_hc + induct_hc^2 + downtime_min + sort`.
Headcount is centred at {HC_REF} to limit collinearity; standard errors are heteroskedasticity-robust (HC3).
Planned volume is used instead of inducted volume because inducted volume is itself an outcome of the shift.

| Term | Coefficient (packages per sort) | 95% CI | p |
|---|---:|---|---|
{coef_rows}

R² = **{fit.rsquared:.4f}** (adjusted {fit.rsquared_adj:.4f}); residual SD
{result["residual_sd"]:,.0f} packages. R² is high mostly because volume differs widely between sorts and
seasons; the residual SD is the better guide to day-to-day precision.

**Diagnostics.**
- Residuals vs fitted: Breusch-Pagan {fmt_p(bp_p)}
  ({"no evidence of" if bp_p > 0.05 else "evidence of"} unequal variance; robust errors are used either way).
- Residual normality: D'Agostino {fmt_p(norm_p)}.
- Autocorrelation: Durbin-Watson {dw:.2f} (2 is none).
- Does the squared term earn its place? F-test against the straight-line model: {fmt_p(quad_p)}.
- VIF: {vif_rows}. Volume and the sort indicators overlap because each sort has its own typical volume.
  That inflates the uncertainty of those terms, not of the staffing curve or downtime
  (VIF {vif["hc_c"]:.1f}, {vif["hc_c2"]:.1f}, {vif["downtime_min"]:.1f}).

![Regression diagnostics](img/02_regression_diagnostics.png)

**What it means for operations.**
- At {HC_REF} inductors, **each extra induct person adds about {result["marginal_per_hour_at_ref"]:.0f}
  packages per hour** (95% CI {result["marginal_per_hour_ci"][0]:.0f} to
  {result["marginal_per_hour_ci"][1]:.0f}), or {marginal(HC_REF):,.0f} per sort.
- The gain shrinks with every person added: about {marginal(18) / SORT_HOURS:.0f} per hour at 18 and
  {marginal(30) / SORT_HOURS:.0f} per hour at 30. The fitted curve flattens at about
  **{vertex:.0f} inductors** (95% CI {vertex_ci[0]:.0f} to {vertex_ci[1]:.0f}). We rarely observed staffing
  that high (maximum {result["observed_hc_range"][1]}), so treat the flattening point as an extrapolation.
- **Each minute of unplanned downtime costs about {-fit.params["downtime_min"]:.0f} packages**
  (95% CI {-ci.loc["downtime_min", 1]:.0f} to {-ci.loc["downtime_min", 0]:.0f}).
- Each additional planned package yields {fit.params["planned_packages"]:.2f} sorted packages; the rest is
  carried as backlog.
"""
    return result, md


# ---------------------------------------------------------------------------
# 3. PM change: before/after with controls
# ---------------------------------------------------------------------------
def detect_pm_change(pm: pd.DataFrame) -> tuple[str, pd.Timestamp, float, float]:
    """Find the line whose belt-tracking cadence changed, and when, from the PM log alone."""
    tracking = pm[pm.pm_type == "BELT_TRACKING"].copy()
    tracking["gap"] = tracking.groupby("asset_id").pm_date.diff().dt.days
    short = tracking[tracking.gap < 6].sort_values("pm_date")
    if short.asset_id.nunique() != 1:
        raise ValueError(f"expected exactly one line with a new cadence, found {short.asset_id.unique()}")
    asset, date = short.asset_id.iloc[0], short.pm_date.iloc[0]
    gaps = tracking[tracking.asset_id == asset]
    before = float(gaps.loc[gaps.pm_date < date, "gap"].mean())
    after = float(gaps.loc[gaps.pm_date > date, "gap"].mean())
    return asset.split("-")[0], date, before, after


def did_percent(pre_t, post_t, pre_c, post_c) -> float:
    """Treated change net of control change, as a share of the treated line's expected level."""
    expected = pre_t.mean() + (post_c.mean() - pre_c.mean())
    return 100 * (post_t.mean() - expected) / expected


def analyze_intervention(d: dict) -> tuple[dict, str]:
    line, change, gap_before, gap_after = detect_pm_change(d["pm"])
    controls = ["L1", "L2"]
    wide = d["lines"].pivot(index="sort_date", columns="line", values="jam_min")
    treated, control = wide[line], wide[controls].mean(axis=1)
    post = wide.index >= change
    pre_t, post_t = treated[~post], treated[post]
    pre_c, post_c = control[~post], control[post]

    welch = stats.ttest_ind(post_t, pre_t, equal_var=False)
    welch_ci = welch.confidence_interval()
    gap = treated - control
    did = stats.ttest_ind(gap[post], gap[~post], equal_var=False)
    did_ci = did.confidence_interval()
    did_est = float(gap[post].mean() - gap[~post].mean())

    panel = d["lines"][d["lines"].line.isin([line, *controls])].copy()
    panel["treated"] = (panel.line == line).astype(int)
    panel["post"] = (panel.sort_date >= change).astype(int)
    ols = smf.ols("jam_min ~ treated * post", panel).fit(
        cov_type="cluster", cov_kwds={"groups": panel.day_index}
    )

    rng = np.random.default_rng(RNG_SEED)
    pre_m = np.column_stack([pre_t, pre_c])
    post_m = np.column_stack([post_t, post_c])
    boot = []
    for _ in range(N_BOOT):
        a = pre_m[rng.integers(0, len(pre_m), len(pre_m))]
        b = post_m[rng.integers(0, len(post_m), len(post_m))]
        boot.append(did_percent(a[:, 0], b[:, 0], a[:, 1], b[:, 1]))
    pct = float(did_percent(pre_t, post_t, pre_c, post_c))
    pct_ci = [float(x) for x in np.percentile(boot, [2.5, 97.5])]

    pre_gap = gap[~post]
    trend = sm.OLS(pre_gap.to_numpy(), sm.add_constant(np.arange(len(pre_gap)))).fit()
    parallel_p = float(trend.pvalues[1])
    mid = len(pre_gap) // 2
    placebo = stats.ttest_ind(pre_gap.iloc[mid:], pre_gap.iloc[:mid], equal_var=False)
    others = {}
    for other in [x for x in ["L5", "L6"] if x != line]:
        g = wide[other] - control
        others[other] = float(stats.ttest_ind(g[post], g[~post], equal_var=False).pvalue)

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(11, 6), sharex=True)
    for series, label, color in (
        (treated, f"{line} (PM changed)", style.BLUE),
        (control, "Lines 1-2 average (no change)", style.MUTED),
    ):
        ax1.plot(series.rolling(7, min_periods=7).mean(), label=label, color=color)
    ax1.axvline(change, color=style.INK, linestyle="--", linewidth=1)
    ax1.set(title="Jam-related downtime, 7-day average", ylabel="minutes per day")
    ax1.legend(loc="upper left")
    ax2.plot(gap.rolling(7, min_periods=7).mean(), color=style.BLUE)
    for mask in (~post, post):
        ax2.hlines(
            gap[mask].mean(), wide.index[mask][0], wide.index[mask][-1], color=style.INK, linewidth=1.5
        )
    ax2.axvline(change, color=style.INK, linestyle="--", linewidth=1)
    ax2.axhline(0, color=style.GRID)
    ax2.set(title=f"{line} minus control, with before and after means", ylabel="minutes per day")
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
    save(fig, "03_pm_change_did.png")

    result = {
        "line": line,
        "controls": controls,
        "change_date": change.strftime("%Y-%m-%d"),
        "cadence_days_before": gap_before,
        "cadence_days_after": gap_after,
        "days_before": int((~post).sum()),
        "days_after": int(post.sum()),
        "treated_before": float(pre_t.mean()),
        "treated_after": float(post_t.mean()),
        "control_before": float(pre_c.mean()),
        "control_after": float(post_c.mean()),
        "welch_diff": float(post_t.mean() - pre_t.mean()),
        "welch_ci": [float(welch_ci.low), float(welch_ci.high)],
        "welch_p": float(welch.pvalue),
        "did_minutes": did_est,
        "did_ci": [float(did_ci.low), float(did_ci.high)],
        "did_p": float(did.pvalue),
        "did_ols_p_clustered": float(ols.pvalues["treated:post"]),
        "did_pct": pct,
        "did_pct_ci": pct_ci,
        "parallel_trend_p": parallel_p,
        "placebo_p": float(placebo.pvalue),
        "other_line_placebo_p": others,
    }
    r = result
    md = f"""## 3. Did the {line} PM change work? (before/after with a control group)

**Business question.** The PM log shows {line} belt tracking moved from every {gap_before:.1f} days to every
{gap_after:.1f} days starting **{r["change_date"]}** (found from the log, not assumed). Did jam-related
downtime (jams plus belt tracking stops) fall because of it?

**Method.** Daily jam-related minutes per line, {r["days_before"]} days before and {r["days_after"]} after.
First a Welch t-test on {line} alone. Then difference-in-differences (DiD) against Lines 1-2, which kept
their schedule: compare the daily gap ({line} minus control average) before and after. This is the logic of a
controlled experiment applied to a change that was already made.

| | Before (min/day) | After (min/day) | Change |
|---|---:|---:|---:|
| {line} | {r["treated_before"]:.1f} | {r["treated_after"]:.1f} | {r["welch_diff"]:+.1f} |
| Lines 1-2 | {r["control_before"]:.1f} | {r["control_after"]:.1f} \
| {r["control_after"] - r["control_before"]:+.1f} |

**Assumption checks.**
- Welch's test does not assume equal variances. Group sizes make the means close to normal.
- Parallel trends: before the change the gap shows
  {"no significant" if parallel_p > 0.05 else "a significant"} drift ({fmt_p(parallel_p)}).
- Placebo: pretending the change happened halfway through the "before" period gives {fmt_p(r["placebo_p"])}
  ({"no false effect" if r["placebo_p"] > 0.05 else "a false effect, so be careful"}).

**Result.**
- Simple before/after: {r["welch_diff"]:+.1f} min/day (95% CI {r["welch_ci"][0]:+.1f} to
  {r["welch_ci"][1]:+.1f}), {fmt_p(r["welch_p"])}.
- **DiD: {r["did_minutes"]:+.1f} min/day** (95% CI {r["did_ci"][0]:+.1f} to {r["did_ci"][1]:+.1f}),
  {fmt_p(r["did_p"])}; regression with day-clustered errors, {fmt_p(r["did_ols_p_clustered"])}.
- **Relative effect: {pct:.0f}%** (bootstrap 95% CI {pct_ci[0]:.0f}% to {pct_ci[1]:.0f}%), measured against
  what {line} would have done had it moved like the control lines.

![Difference-in-differences](img/03_pm_change_did.png)

**What it means for operations.** The unchanged control lines moved
{r["control_after"] - r["control_before"]:+.0f} min/day after {r["change_date"]}, as volume rose into peak
season. A before/after comparison on {line} alone shows a change of only {r["welch_diff"]:+.0f} min/day
and so misses part of the benefit. Against the controls, the
extra PM visit is worth about **{abs(did_est):.0f} minutes per day on {line}**. The confidence interval is
wide, so plan on the low end and keep measuring after rollout.
"""
    return result, md


# ---------------------------------------------------------------------------
# 4. Jam trend and control chart
# ---------------------------------------------------------------------------
def trend_stats(day: np.ndarray, y: np.ndarray) -> dict:
    mk = stats.kendalltau(day, y)
    sen = stats.theilslopes(y, day)
    ols = sm.OLS(y, sm.add_constant(day)).fit(cov_type="HAC", cov_kwds={"maxlags": 7})
    start = ols.params[0] + ols.params[1] * day.min()
    end = ols.params[0] + ols.params[1] * day.max()
    return {
        "mk_tau": float(mk.statistic),
        "mk_p": float(mk.pvalue),
        "sen_slope_per_30d": float(30 * sen.slope),
        "ols_slope_per_30d": float(30 * ols.params[1]),
        "ols_ci_per_30d": [float(30 * v) for v in ols.conf_int()[1]],
        "ols_p": float(ols.pvalues[1]),
        "fitted_start": float(start),
        "fitted_end": float(end),
        "end_to_start_ratio": float(end / start),
    }


def analyze_trend(d: dict) -> tuple[dict, str]:
    lines = d["lines"].copy()
    lines["rate"] = 1000 * lines.jams / lines.packages_inducted
    by_line = {
        line: trend_stats(g.day_index.to_numpy(float), g.rate.to_numpy(float))
        for line, g in lines.groupby("line")
    }
    alpha = 0.05 / len(by_line)
    rising = [k for k, v in by_line.items() if v["mk_p"] < alpha and v["sen_slope_per_30d"] > 0]
    worst = max(by_line, key=lambda k: by_line[k]["ols_slope_per_30d"])
    t = by_line[worst]

    g = lines[lines.line == worst].reset_index(drop=True)
    baseline = g[g.day_index < 30]
    ubar = baseline.jams.sum() / (baseline.packages_inducted.sum() / 1000)
    n = g.packages_inducted / 1000
    ucl = ubar + 3 * np.sqrt(ubar / n)
    lcl = np.maximum(0, ubar - 3 * np.sqrt(ubar / n))
    above = g.rate > ucl
    run = (g.rate > ubar).astype(int)
    run_length = run.groupby((run == 0).cumsum()).cumsum()
    run_signal = run_length >= 8
    z = (baseline.rate - ubar) / np.sqrt(ubar / (baseline.packages_inducted / 1000))
    dispersion = float((z**2).sum() / (len(z) - 1))
    first_point = g.sort_date[above & (g.day_index >= 30)].min()
    first_run = g.sort_date[run_signal & (g.day_index >= 30)].min()

    # same limits on the other lines, to show the chart does not cry wolf
    false_alarm = {}
    for other, o in lines[lines.line != worst].groupby("line"):
        base = o[o.day_index < 30]
        u = base.jams.sum() / (base.packages_inducted.sum() / 1000)
        limit = u + 3 * np.sqrt(u / (o.packages_inducted / 1000))
        false_alarm[other] = int(((o.rate > limit) & (o.day_index >= 30)).sum())

    stops = d["downtime"]
    minor = stops[(stops.asset_id == f"{worst}-GB") & (stops.cause_code == "MINOR_STOP")]
    minor_daily = (
        minor.groupby("day_index").size().reindex(range(int(lines.day_index.max()) + 1), fill_value=0)
    )
    minor_trend = trend_stats(minor_daily.index.to_numpy(float), minor_daily.to_numpy(float))
    minor_first, minor_last = int(minor_daily.iloc[:30].sum()), int(minor_daily.iloc[-30:].sum())

    fig, (ax1, ax2) = plt.subplots(
        2, 1, figsize=(11, 6.4), sharex=True, gridspec_kw={"height_ratios": [1.6, 1]}
    )
    ax1.plot(g.sort_date, g.rate, color=style.BLUE, linewidth=1, marker="o", markersize=3, label="daily rate")
    ax1.scatter(
        g.sort_date[above],
        g.rate[above],
        color=style.RED,
        s=36,
        zorder=3,
        marker="D",
        label="above upper limit",
    )
    ax1.plot(
        g.sort_date, ucl, color=style.INK_SOFT, linestyle="--", linewidth=1, label="control limits (3 sigma)"
    )
    ax1.plot(g.sort_date, lcl, color=style.INK_SOFT, linestyle="--", linewidth=1)
    ax1.axhline(ubar, color=style.INK, linewidth=1, label="baseline mean (first 30 days)")
    ax1.set(title=f"u-chart: {worst} jams per 1,000 packages", ylabel="jams per 1,000")
    ax1.legend(ncol=4, loc="upper left", fontsize=9)
    ax1.set_ylim(0, max(g.rate.max(), ucl.max()) * 1.18)
    for line, o in lines.groupby("line"):
        ax2.plot(
            o.sort_date,
            o.rate.rolling(14, min_periods=14).mean(),
            color=style.BLUE if line == worst else style.MUTED,
            zorder=3 if line == worst else 2,
            label=line if line == worst else None,
        )
    ax2.plot([], [], color=style.MUTED, label="other lines")
    ax2.set(title="All lines, 14-day average", ylabel="jams per 1,000")
    ax2.legend(loc="upper left", fontsize=9)
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
    save(fig, "04_jam_trend_control_chart.png")

    result = {
        "worst_line": worst,
        "rising_lines": rising,
        "by_line": by_line,
        "bonferroni_alpha": alpha,
        "u_bar": float(ubar),
        "baseline_dispersion": dispersion,
        "points_above_ucl": int(above.sum()),
        "points_above_ucl_last30": int(above.iloc[-30:].sum()),
        "first_point_signal": None if pd.isna(first_point) else first_point.strftime("%Y-%m-%d"),
        "first_run_signal": None if pd.isna(first_run) else first_run.strftime("%Y-%m-%d"),
        "other_lines_points_above_ucl": false_alarm,
        "gearbox_minor_stops_first30": minor_first,
        "gearbox_minor_stops_last30": minor_last,
        "gearbox_minor_stop_mk_p": minor_trend["mk_p"],
    }
    rows = "\n".join(
        f"| {k} | {v['sen_slope_per_30d']:+.3f} | {v['ols_slope_per_30d']:+.3f} "
        f"| {v['mk_tau']:+.2f} | {fmt_p(v['mk_p'])} | {'**rising**' if k in rising else ''} |"
        for k, v in by_line.items()
    )
    md = f"""## 4. Is a line getting worse? (trend test and control chart)

**Business question.** Is any line's jam rate drifting upward, and when should we have noticed?

**Method.** For each line's daily jams per 1,000 packages: Mann-Kendall trend test with the Theil-Sen
slope, plus OLS on day number with autocorrelation-robust (Newey-West) errors. Significance threshold is
Bonferroni-adjusted for six lines (p < {alpha:.4f}). Then a u-chart (defects per unit with varying volume)
whose limits are frozen from the first 30 days.

| Line | Sen slope per 30 days | OLS slope per 30 days | Kendall tau | Mann-Kendall p | Verdict |
|---|---:|---:|---:|---|---|
{rows}

**Assumption checks.** Mann-Kendall needs no normality. The u-chart assumes jam counts are roughly
Poisson: baseline dispersion is {dispersion:.2f} (1.0 is ideal;
{"acceptable" if dispersion < 1.5 else "over-dispersed, so limits are optimistic"}).

**Result.** Rising line(s): **{", ".join(rising) or "none"}**. {worst} climbs from a fitted
{t["fitted_start"]:.2f} to {t["fitted_end"]:.2f} jams per 1,000, **{t["end_to_start_ratio"]:.1f} times** its
starting rate ({fmt_p(t["mk_p"])}). The chart flags **{result["points_above_ucl"]} days above the upper
limit** ({result["points_above_ucl_last30"]} of them in the last 30). First single-point signal after the
baseline: {result["first_point_signal"]}; first run of 8 days above the mean:
{result["first_run_signal"]}. Over the same period the other lines had
{", ".join(f"{k}: {v}" for k, v in false_alarm.items())} points above their own limits.

Gearbox minor stops on {worst} went from {minor_first} in the first 30 days to {minor_last} in the last 30
(Mann-Kendall {fmt_p(minor_trend["mk_p"])}).

![u-chart](img/04_jam_trend_control_chart.png)

**What it means for operations.** {worst} is degrading and the gearbox is the leading suspect: its minor
stops rise alongside the jam rate. A run rule on a u-chart would have raised a work order on
{result["first_run_signal"]}, long before the daily numbers looked alarming. Inspect the gearbox (oil
analysis, vibration, temperature) to confirm before replacing it; the data shows correlation, not a teardown.
"""
    return result, md


# ---------------------------------------------------------------------------
# 5. Pareto and the photo-eye driver
# ---------------------------------------------------------------------------
def analyze_pareto(d: dict) -> tuple[dict, str]:
    p = d["pareto"]
    by_count = p.sort_values("rank_by_count")
    top_count, top_min = by_count.iloc[0], p.iloc[0]

    stops = d["downtime"]
    env = d["env"].set_index("sort_date")
    daily = (
        stops.groupby(["sort_date", "cause_code"])
        .size()
        .unstack(fill_value=0)
        .reindex(env.index, fill_value=0)
    )
    cause = top_count.cause_code
    correlations = {c: float(stats.pearsonr(env.dust_index, daily[c]).statistic) for c in daily.columns}
    r = stats.pearsonr(env.dust_index, daily[cause])
    rho = stats.spearmanr(env.dust_index, daily[cause])
    x = sm.add_constant(env[["dust_index", "humidity_pct"]])
    poisson = sm.GLM(daily[cause], x, family=sm.families.Poisson()).fit(scale="X2")
    rate_per_10 = float(np.exp(10 * poisson.params["dust_index"]))
    rate_ci = [float(v) for v in np.exp(10 * poisson.conf_int().loc["dust_index"])]
    dusty = env.dust_index >= env.dust_index.quantile(0.8)
    dusty_lift = float(daily.loc[dusty, cause].mean() / daily.loc[~dusty, cause].mean())

    fig, axes = plt.subplots(1, 2, figsize=(13, 4.6))
    for ax, frame, value, cum, title, ylabel in (
        (axes[0], p, "downtime_min", "cumulative_pct_of_minutes", "Ranked by downtime minutes", "minutes"),
        (axes[1], by_count, "events", "cumulative_pct_of_events", "Ranked by number of stops", "stops"),
    ):
        total = frame[value].sum()
        share = 100 * frame[value] / total
        colors = [
            style.BLUE if c == cause else style.ORANGE if c == top_min.cause_code else style.MUTED
            for c in frame.cause_code
        ]
        ax.bar(frame.cause_code, share, color=colors, width=0.7)
        # bars and cumulative line share one percentage axis
        ax.plot(frame.cause_code, frame[cum], color=style.INK, marker="o", markersize=4, linewidth=1.2)
        for i, (v, s) in enumerate(zip(frame[value].iloc[:3], share.iloc[:3], strict=True)):
            ax.text(i, s + 1.5, f"{v:,.0f}", ha="center", fontsize=8)
        ax.set(title=title, ylabel=f"% of all {ylabel} (bar), cumulative (line)", ylim=(0, 105))
        ax.tick_params(axis="x", rotation=45)
        ax.grid(axis="x", visible=False)
    fig.tight_layout()
    save(fig, "05_pareto.png")

    fig, ax = plt.subplots(figsize=(7, 4.2))
    ax.scatter(env.dust_index, daily[cause], color=style.BLUE, s=22, alpha=0.75)
    grid = pd.DataFrame(
        {
            "const": 1.0,
            "dust_index": np.linspace(env.dust_index.min(), env.dust_index.max(), 80),
            "humidity_pct": env.humidity_pct.mean(),
        }
    )
    ax.plot(grid.dust_index, poisson.predict(grid), color=style.INK, linewidth=1.5)
    ax.set(title=f"{cause} stops per day vs dust index", xlabel="dust index", ylabel="stops per day")
    save(fig, "06_photo_eye_dust.png")

    result = {
        "top_by_count": str(top_count.cause_code),
        "top_by_minutes": str(top_min.cause_code),
        "causes": p[
            ["cause_code", "events", "downtime_min", "avg_duration_min", "rank_by_minutes", "rank_by_count"]
        ].to_dict("records"),
        "top_count_share_events": float(top_count.pct_of_events),
        "top_count_share_minutes": float(top_count.pct_of_minutes),
        "dust_correlation": float(r.statistic),
        "dust_correlation_p": float(r.pvalue),
        "dust_spearman": float(rho.statistic),
        "dust_correlation_by_cause": correlations,
        "dust_rate_ratio_per_10": rate_per_10,
        "dust_rate_ratio_ci": rate_ci,
        "dusty_day_lift": dusty_lift,
        "dusty_threshold": float(env.dust_index.quantile(0.8)),
    }
    rows = "\n".join(
        f"| {c.cause_code} | {c.events:,.0f} | {c.rank_by_count:.0f} | {c.downtime_min:,.0f} "
        f"| {c.rank_by_minutes:.0f} | {c.avg_duration_min:.1f} |"
        for c in p.itertuples()
    )
    other_max = max(abs(v) for k, v in correlations.items() if k != cause)
    costliest = p.sort_values("avg_duration_min", ascending=False).iloc[0]
    md = f"""## 5. Which causes matter? (Pareto, and why photo eyes spike)

**Business question.** Where should maintenance effort go, and is "most frequent" the same as "most costly"?

**Method.** Pareto ranking of unplanned stops by count and by minutes. For the most frequent cause, Pearson
and Spearman correlation of daily count with the dust index, and a Poisson regression (dust plus humidity,
with a dispersion correction).

| Cause | Stops | Rank by count | Minutes | Rank by minutes | Avg min per stop |
|---|---:|---:|---:|---:|---:|
{rows}

![Pareto](img/05_pareto.png)

**Result.**
- **{top_count.cause_code} is the top cause by count** ({top_count.pct_of_events:.0f}% of stops) but only
  {top_count.pct_of_minutes:.0f}% of minutes. **{top_min.cause_code} is the top cause by minutes**
  ({top_min.pct_of_minutes:.0f}%).
- Dust: daily {cause} count correlates with the dust index, r = {r.statistic:.2f} ({fmt_p(r.pvalue)}),
  Spearman rho = {rho.statistic:.2f}. The strongest correlation among all other causes is {other_max:.2f}.
- Each +10 points of dust index multiplies the {cause} rate by **{rate_per_10:.2f}**
  (95% CI {rate_ci[0]:.2f} to {rate_ci[1]:.2f}). The dustiest 20% of days (index
  {result["dusty_threshold"]:.0f}+) see {100 * (dusty_lift - 1):.0f}% more of these stops.

![Dust and photo eyes](img/06_photo_eye_dust.png)

**What it means for operations.** "Most frequent" is what people remember; "most costly" is what the
schedule feels. A {top_count.cause_code} stop averages {top_count.avg_duration_min:.1f} minutes, while a
{costliest.cause_code} stop averages {costliest.avg_duration_min:.1f}. Chasing the call count would put the
effort in the wrong order for downtime. Photo eyes still deserve a cheap, targeted fix: trigger an extra
lens cleaning when the dust forecast is high.
"""
    return result, md


def main() -> None:
    style.apply()
    IMG.mkdir(exist_ok=True)
    data = load()
    results, sections = {}, []
    for key, fn in (
        ("mttr", analyze_mttr),
        ("regression", analyze_regression),
        ("intervention", analyze_intervention),
        ("trend", analyze_trend),
        ("pareto", analyze_pareto),
    ):
        results[key], md = fn(data)
        sections.append(md)
        print(f"{key}: done")

    m, g, i, t, p = (results[k] for k in ("mttr", "regression", "intervention", "trend", "pareto"))
    summary = f"""# Statistics report: sort hub throughput and downtime

*Synthetic data from a generic parcel sort hub. Generated by `analysis/stats.py`; do not edit by hand.*

## Summary

1. Night repairs run **{100 * (m["night_day_ratio"] - 1):.0f}% longer** than Day.
2. Each extra inductor adds about **{g["marginal_per_hour_at_ref"]:.0f} packages per hour** at
   {g["hc_ref"]}, with diminishing returns; each downtime minute costs about
   **{-g["coef"]["downtime_min"]:.0f} packages**.
3. The {i["line"]} PM change cut jam-related downtime **{abs(i["did_pct"]):.0f}%** relative to unchanged
   lines.
4. {t["worst_line"]} jam rate is **{t["by_line"][t["worst_line"]]["end_to_start_ratio"]:.1f} times** its
   starting level and out of statistical control.
5. {p["top_by_count"]} is the most frequent cause; {p["top_by_minutes"]} costs the most minutes.
"""
    (HERE / "STATS_REPORT.md").write_text("\n".join([summary, *sections]))
    (HERE / "stats_results.json").write_text(json.dumps(results, indent=2) + "\n")
    print("wrote analysis/STATS_REPORT.md and analysis/stats_results.json")


if __name__ == "__main__":
    main()
