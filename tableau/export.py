"""Export small, tidy, Tableau-ready CSVs from the marts.

uv run python -m tableau.export
"""

import json
import os
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent / "data"


def queries(change_date: str, changed: str, controls: list[str], worst: str, u_bar: float) -> dict:
    control_list = ", ".join(f"'{c}'" for c in controls)
    return {
        "sort_daily": """
            select sort_date as "Sort Date", sort_name as "Sort",
                   planned_packages as "Planned Packages", packages_sorted as "Packages Sorted",
                   missorts as "Missorts", labor_hours as "Labor Hours",
                   round(downtime_min, 2) as "Downtime Minutes",
                   (select count(*) from stg_equipment) * 300 as "Scheduled Asset Minutes",
                   induct_hc as "Induct Headcount", maintenance_hc as "Maintenance Techs",
                   dust_index as "Dust Index"
            from mart_sort_kpis order by 1, 2""",
        "downtime_cause_daily": """
            select sort_date as "Sort Date", sort_name as "Sort", cause_code as "Cause",
                   cause_category as "Cause Category", count(*) as "Stops",
                   round(sum(duration_min), 2) as "Downtime Minutes"
            from fct_downtime where is_failure group by all order by 1, 2, 3""",
        "asset_reliability": """
            select asset_id as "Asset", line as "Line", asset_type as "Asset Type",
                   criticality as "Criticality", install_year as "Install Year",
                   failure_events as "Failures", round(downtime_min, 1) as "Downtime Minutes",
                   round(mtbf_hours, 3) as "MTBF Hours", round(mttr_min, 3) as "MTTR Minutes",
                   round(availability_pct, 4) as "Availability Pct",
                   round(trend_pct_per_30d, 2) as "Failure Trend Pct per 30 Days"
            from mart_equipment_reliability order by 1""",
        "line_daily": f"""
            select sort_date as "Sort Date", day_index as "Day Number", line as "Line",
                   case when line = '{changed}' then 'Changed PM ({changed})'
                        when line in ({control_list}) then 'Control lines'
                        else 'Other lines' end as "PM Group",
                   case when sort_date < date '{change_date}' then '1 Before' else '2 After' end
                       as "PM Period",
                   sum(packages_inducted) as "Packages Inducted", sum(jams) as "Jams",
                   round(sum(jam_related_downtime_min), 2) as "Jam Related Downtime Minutes",
                   round(sum(downtime_min), 2) as "Downtime Minutes"
            from fct_throughput_daily group by all order by 1, 3""",
        "jam_control_chart": f"""
            with d as (
                select sort_date, day_index, sum(jams) as jams, sum(packages_inducted) / 1000.0 as units
                from fct_throughput_daily where line = '{worst}' group by all
            )
            select sort_date as "Sort Date", '{worst}' as "Line",
                   round(jams / units, 4) as "Jams per 1000",
                   {u_bar} as "Center Line",
                   round({u_bar} + 3 * sqrt({u_bar} / units), 4) as "Upper Control Limit",
                   round(greatest(0, {u_bar} - 3 * sqrt({u_bar} / units)), 4) as "Lower Control Limit",
                   case when jams / units > {u_bar} + 3 * sqrt({u_bar} / units) then 'Above limit'
                        when jams / units < {u_bar} - 3 * sqrt({u_bar} / units) then 'Below limit'
                        else 'In control' end as "Signal",
                   case when day_index < 30 then 'Baseline' else 'Monitoring' end as "Phase"
            from d order by 1""",
    }


def main() -> None:
    stats = json.loads((ROOT / "analysis" / "stats_results.json").read_text())
    i, t = stats["intervention"], stats["trend"]
    OUT.mkdir(exist_ok=True)
    con = duckdb.connect(
        os.environ.get("HUB_DB", "warehouse/hub.duckdb"), read_only=True, config={"threads": 1}
    )
    sql = queries(i["change_date"], i["line"], i["controls"], t["worst_line"], round(t["u_bar"], 6))
    for name, query in sql.items():
        df = con.execute(query).df()
        df.to_csv(OUT / f"{name}.csv", index=False, date_format="%Y-%m-%d")
        print(f"{name:22s} {len(df):>6,d} rows")


if __name__ == "__main__":
    main()
