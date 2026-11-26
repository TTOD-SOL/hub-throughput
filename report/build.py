"""Build the static HTML report into report/site/ (self-contained; no external requests).

uv run python -m report.build
"""

import json
import os
from pathlib import Path

import duckdb
import pandas as pd
import plotly.graph_objects as go
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from plotly.offline import get_plotlyjs

from analysis.style import BLUE, GRID, INK, INK_SOFT, MUTED, ORANGE, RED, SORT_COLORS, SORT_ORDER

ROOT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
SITE = HERE / "site"
REPO_URL = "https://github.com/TTOD-SOL/hub-throughput"


def read_json(path: str) -> dict:
    return json.loads((ROOT / path).read_text())


def style(fig: go.Figure, height: int = 340, legend: bool = True) -> str:
    fig.update_layout(
        height=height,
        margin={"l": 52, "r": 12, "t": 36 if legend else 16, "b": 40},
        paper_bgcolor="#ffffff",
        plot_bgcolor="#ffffff",
        font={"family": "system-ui, -apple-system, Segoe UI, sans-serif", "size": 12, "color": INK},
        showlegend=legend,
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "x": 0},
        hoverlabel={"bgcolor": "#ffffff", "font": {"color": INK}},
    )
    fig.update_xaxes(showgrid=False, linecolor=GRID, tickfont={"color": INK_SOFT}, automargin=True)
    fig.update_yaxes(gridcolor=GRID, zeroline=False, tickfont={"color": INK_SOFT}, automargin=True)
    return fig.to_html(
        full_html=False,
        include_plotlyjs=False,
        config={"responsive": True, "displaylogo": False, "displayModeBar": False},
    )


def throughput_chart(kpis: pd.DataFrame) -> str:
    fig = go.Figure()
    weekly = (
        kpis.assign(week=kpis.sort_date - pd.to_timedelta(kpis.day_index % 7, unit="D"))
        .groupby(["sort_name", "week"])
        .agg(packages=("packages_sorted", "mean"), days=("sort_date", "nunique"))
        .reset_index()
    )
    weekly = weekly[weekly.days == 7]  # a partial last week would read as a drop
    for sort in SORT_ORDER:
        w = weekly[weekly.sort_name == sort]
        fig.add_scatter(
            x=w.week,
            y=w.packages,
            name=sort,
            mode="lines",
            line={"color": SORT_COLORS[sort], "width": 2},
            hovertemplate="%{y:,.0f}",
        )
    fig.update_layout(hovermode="x unified")
    fig.update_yaxes(title="packages per day")
    return style(fig)


def pareto_chart(pareto: pd.DataFrame, share: str, value: str, unit: str, highlight: dict) -> str:
    p = pareto.sort_values(share, ascending=True)
    fig = go.Figure(
        go.Bar(
            x=p[share],
            y=p.cause_code,
            orientation="h",
            marker_color=[highlight.get(c, MUTED) for c in p.cause_code],
            customdata=p[value],
            text=[f"{v:.0f}%" for v in p[share]],
            textposition="outside",
            cliponaxis=False,
            hovertemplate="%{y}: %{customdata:,.0f} " + unit + "<extra></extra>",
        )
    )
    fig.update_xaxes(showticklabels=False, range=[0, 60])
    return style(fig, 320, legend=False)


def mttr_chart(mttr: dict) -> str:
    values = [mttr["mttr_by_sort"][s] for s in SORT_ORDER]
    fig = go.Figure(
        go.Bar(
            x=SORT_ORDER,
            y=values,
            width=0.55,
            marker_color=[BLUE if s == mttr["longest_sort"] else MUTED for s in SORT_ORDER],
            text=[f"{v:.1f} min" for v in values],
            textposition="outside",
            hovertemplate="%{x}: %{y:.2f} min<extra></extra>",
        )
    )
    fig.update_yaxes(title="mean repair minutes", range=[0, max(values) * 1.18])
    return style(fig, 300, legend=False)


def control_chart(chart: pd.DataFrame, line: str) -> str:
    fig = go.Figure()
    for column, name, dash in (
        ("Upper Control Limit", "Control limits", "dash"),
        ("Lower Control Limit", None, "dash"),
        ("Center Line", "Baseline mean", "solid"),
    ):
        fig.add_scatter(
            x=chart["Sort Date"],
            y=chart[column],
            name=name or "",
            showlegend=name is not None,
            mode="lines",
            line={"color": INK_SOFT, "width": 1, "dash": dash},
            hoverinfo="skip",
        )
    fig.add_scatter(
        x=chart["Sort Date"],
        y=chart["Jams per 1000"],
        name=f"{line} daily rate",
        mode="lines+markers",
        line={"color": BLUE, "width": 1.5},
        marker={"size": 5},
        hovertemplate="%{x|%b %d}: %{y:.2f}",
    )
    out = chart[chart.Signal == "Above limit"]
    fig.add_scatter(
        x=out["Sort Date"],
        y=out["Jams per 1000"],
        name="Above limit",
        mode="markers",
        marker={"color": RED, "size": 9, "symbol": "diamond"},
        hoverinfo="skip",
    )
    fig.update_yaxes(title="jams per 1,000 packages", rangemode="tozero")
    return style(fig, 360)


def intervention_chart(lines: pd.DataFrame, effect: dict) -> str:
    wide = lines.pivot(index="Sort Date", columns="Line", values="Jam Related Downtime Minutes")
    series = (
        (wide[effect["line"]], f"{effect['line']} (PM changed)", BLUE),
        (wide[effect["controls"]].mean(axis=1), "Control lines average", MUTED),
    )
    fig = go.Figure()
    for values, name, color in series:
        smooth = values.rolling(7).mean()
        fig.add_scatter(
            x=smooth.index,
            y=smooth,
            name=name,
            mode="lines",
            line={"color": color, "width": 2},
            hovertemplate="%{y:.0f} min",
        )
    fig.add_vline(x=effect["change_date"], line={"color": INK, "width": 1, "dash": "dash"})
    fig.update_layout(hovermode="x unified")
    fig.update_yaxes(title="jam-related min/day (7-day avg)")
    return style(fig)


def scenario_chart(sim: dict) -> str:
    rows = [r for r in sim["scenarios"] if r["sort"] == "Night" and r["scenario"] != "baseline"]
    fig = go.Figure()
    for demand, color, name in (("typical", BLUE, "Typical day"), ("peak", ORANGE, "Peak day")):
        r = [x for x in rows if x["demand"] == demand]
        means = [-x["delta_backlog"]["mean"] for x in r]
        fig.add_bar(
            x=[x["scenario"] for x in r],
            y=means,
            name=name,
            marker_color=color,
            error_y={
                "type": "data",
                "array": [(x["delta_backlog"]["high"] - x["delta_backlog"]["low"]) / 2 for x in r],
                "color": INK_SOFT,
                "thickness": 1,
            },
            hovertemplate="%{x}: %{y:,.0f} fewer unsorted packages",
        )
    fig.update_layout(barmode="group", bargroupgap=0.08)
    fig.update_yaxes(title="fewer unsorted packages per Night sort")
    return style(fig, 320)


def build() -> Path:
    con = duckdb.connect(
        os.environ.get("HUB_DB", str(ROOT / "warehouse" / "hub.duckdb")),
        read_only=True,
        config={"threads": 1},
    )
    kpis = con.execute("select * from mart_sort_kpis order by sort_date, sort_name").df()
    pareto = con.execute("select * from mart_pareto_causes order by rank_by_minutes").df()
    assets = con.execute("select * from mart_equipment_reliability order by downtime_min desc limit 10").df()
    stats = read_json("analysis/stats_results.json")
    sim = read_json("sim/results.json")
    roi = read_json("analysis/roi_results.json")
    chart = pd.read_csv(ROOT / "tableau/data/jam_control_chart.csv", parse_dates=["Sort Date"])
    lines = pd.read_csv(ROOT / "tableau/data/line_daily.csv", parse_dates=["Sort Date"])
    cleaning = con.execute("select * from stg_cleaning_log order by step").df()

    days = kpis.sort_date.nunique()
    tiles = [
        ("Packages sorted", f"{kpis.packages_sorted.sum() / 1e6:.2f}M", f"over {days} days"),
        (
            "Packages per labor hour",
            f"{kpis.packages_sorted.sum() / kpis.labor_hours.sum():.1f}",
            "all areas",
        ),
        ("Asset availability", f"{kpis.availability_pct.mean():.2f}%", "average of 42 assets"),
        ("Unplanned downtime", f"{kpis.downtime_min.sum() / days:,.0f}", "stop-minutes per day"),
        (
            "Plan attainment",
            f"{100 * kpis.packages_sorted.sum() / kpis.planned_packages.sum():.1f}%",
            "sorted vs planned",
        ),
    ]
    highlight = {stats["pareto"]["top_by_count"]: BLUE, stats["pareto"]["top_by_minutes"]: ORANGE}
    env = Environment(loader=FileSystemLoader(HERE), autoescape=True, undefined=StrictUndefined)
    html = env.get_template("template.html.j2").render(
        repo_url=REPO_URL,
        start=kpis.sort_date.min().strftime("%b %d, %Y"),
        end=kpis.sort_date.max().strftime("%b %d, %Y"),
        tiles=tiles,
        stats=stats,
        sim=sim,
        roi=roi,
        assets=assets.to_dict("records"),
        cleaning=cleaning.to_dict("records"),
        night=[r for r in sim["scenarios"] if r["sort"] == "Night"],
        max_check_error=max(abs(v["error_pct"]) for v in sim["validation"] if not v["calibrated_on_this"]),
        charts={
            "throughput": throughput_chart(kpis),
            "pareto_minutes": pareto_chart(pareto, "pct_of_minutes", "downtime_min", "minutes", highlight),
            "pareto_stops": pareto_chart(pareto, "pct_of_events", "events", "stops", highlight),
            "mttr": mttr_chart(stats["mttr"]),
            "control": control_chart(chart, stats["trend"]["worst_line"]),
            "intervention": intervention_chart(lines, stats["intervention"]),
            "scenarios": scenario_chart(sim),
        },
    )
    SITE.mkdir(exist_ok=True)
    (SITE / "index.html").write_text(html)
    (SITE / "plotly.min.js").write_text(get_plotlyjs())
    (SITE / ".nojekyll").write_text("")
    return SITE / "index.html"


if __name__ == "__main__":
    path = build()
    print(f"wrote {path} ({path.stat().st_size / 1024:.0f} KB)")
