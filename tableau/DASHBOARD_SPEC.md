# Tableau Public build guide (Mac)

Two dashboards, nine sheet types, about two to three hours the first time. All data is synthetic.

## 0. Setup

1. Download **Tableau Public** (free) from <https://public.tableau.com/app/discover> and install it.
   Create a free Tableau Public account.
2. Get fresh extracts if you changed anything: `make all` (or `uv run python -m tableau.export`).
3. Open Tableau Public. Under **Connect > To a File > Text file**, open `tableau/data/sort_daily.csv`.
4. Add the other files as **separate data sources**, not joins: **Data > New Data Source > Text file**,
   once each for `downtime_cause_daily.csv`, `asset_reliability.csv`, `line_daily.csv` and
   `jam_control_chart.csv`.
5. On each data source tab, check types: `Sort Date` is a **Date** (calendar icon). All counts and minutes are
   **numbers**. `Day Number` and `Install Year` should be **Dimensions** (drag them above the line in the Data
   pane).

> Tableau Public publishes both the workbook and its data to the open web. Only ever use these synthetic files.

### Colors and style (use everywhere)

| Meaning | Hex |
|---|---|
| Preload | `#257DE0` |
| Day | `#F47230` |
| Twilight | `#00B894` |
| Night | `#F2A600` |
| Highlight (the thing to look at) | `#257DE0` |
| Everything else | `#B5B5B5` |
| Out of control only | `#EC4647` |

Format > Workbook: font Tableau Book 10, titles 12 bold. Format > Lines: turn off column gridlines, keep light
row gridlines. Set colors once via **Color > Edit Colors > double-click an item > enter the hex**.

### One sort filter that drives both data sources

1. Right-click empty space in the Data pane > **Create Parameter**. Name `Select Sort`, type **String**,
   allowable values **List**: `All`, `Preload`, `Day`, `Twilight`, `Night`. Current value `All`.
2. In **`sort_daily`** create the calculated field `Sort Filter`:

```
[Select Sort] = "All" OR [Sort] = [Select Sort]
```

3. Switch to **`downtime_cause_daily`** and create the same `Sort Filter` field there.
4. On every Dashboard 1 sheet, drag `Sort Filter` to **Filters** and keep **True**.
5. Right-click the parameter > **Show Parameter**.

---

## Dashboard 1: Hub Operations Overview

### Sheets 1-5: KPI tiles (data: `sort_daily`)

Create these calculated fields:

| Field | Formula | Number format |
|---|---|---|
| `Total Packages` | `SUM([Packages Sorted])` | Number, 0 decimals, units M, 2 decimals |
| `PPLH` | `SUM([Packages Sorted]) / SUM([Labor Hours])` | Number, 1 decimal |
| `Availability %` | `1 - SUM([Downtime Minutes]) / SUM([Scheduled Asset Minutes])` | Percentage, 2 decimals |
| `Total Downtime Min` | `SUM([Downtime Minutes])` | Number, 0 decimals, thousands separator |
| `Plan Attainment %` | `SUM([Packages Sorted]) / SUM([Planned Packages])` | Percentage, 1 decimal |

For each field make one sheet:

- **Marks:** Text. Drag the field to **Text**. Leave Rows and Columns empty.
- **Filters:** `Sort Filter` = True.
- **Text editor** (click Text): value at 26 pt bold, then a new line with the label at 10 pt grey `#666666`.
- Center alignment, **Fit > Entire View**, hide the sheet title.

### Sheet 6: Throughput trend by sort (data: `sort_daily`)

- **Chart:** line.
- **Columns:** `Sort Date` (right-click-drag it, choose the continuous green **WEEK(Sort Date)**).
- **Rows:** calculated field `Avg Daily Packages`:

```
SUM([Packages Sorted]) / COUNTD([Sort Date])
```

- **Color:** `Sort`. **Filters:** `Sort Filter` = True. Also drag `Sort Date` to Filters > Range of dates and
  end it at **2026-01-04**, so a partial last week does not look like a drop.
- Title: "Packages per day by sort (weekly average)". Label line ends: Label > Show mark labels > Line Ends >
  show `Sort` only.

### Sheet 7: Downtime Pareto (data: `downtime_cause_daily`)

- **Chart:** bar, sorted.
- **Columns:** `Cause`. Sort it by field `Downtime Minutes`, Sum, descending.
- **Rows:** `SUM([Downtime Minutes])`.
- Calculated field `Cumulative % of Minutes`:

```
RUNNING_SUM(SUM([Downtime Minutes])) / TOTAL(SUM([Downtime Minutes]))
```

- Drag it to **Label** (format as percentage, 0 decimals). Click it > **Compute Using > Table (Across)**.
  This keeps one axis; the cumulative share reads straight off each bar.
- Calculated field `In Vital Few`:

```
RUNNING_SUM(SUM([Downtime Minutes])) - SUM([Downtime Minutes]) < 0.8 * TOTAL(SUM([Downtime Minutes]))
```

- Drag to **Color** (Compute Using > Table Across): True = `#257DE0`, False = `#B5B5B5`.
- **Filters:** `Sort Filter` = True. **Tooltip:** add `SUM([Stops])`.
- Title: "Downtime minutes by cause (labels = cumulative share)".

### Assemble Dashboard 1

1. **New Dashboard**, size **Fixed 1200 x 800**. Name it `Hub Operations Overview`.
2. Top: a **Text** object with the title and "Synthetic data, generic parcel sort hub".
3. Row 2: a **Horizontal** container with the five KPI sheets; use **Distribute Contents Evenly**.
4. Row 3: Sheet 6 full width. Row 4: Sheet 7 full width.
5. Show the `Select Sort` parameter at the top right (dropdown arrow on any sheet > Parameters).

---

## Dashboard 2: Equipment Reliability

### Sheet 8: MTBF and MTTR by asset (data: `asset_reliability`)

- **Chart:** side-by-side horizontal bars (two measures, two axes side by side, not overlaid).
- **Rows:** `Asset`. **Columns:** `SUM([MTBF Hours])`, then `SUM([MTTR Minutes])`.
- **Filters:** `Asset` > **Top** tab > Top 15 by `Downtime Minutes` (Sum).
- Sort `Asset` by `Downtime Minutes` descending.
- **Color** (set on the "All" marks card): calculated field `Highlight L4`:

```
IF [Line] = "L4" THEN "Line 4" ELSE "Other" END
```

- **Tooltip:** `Availability Pct`, `Failures`, `Failure Trend Pct per 30 Days`, `Install Year`.
- Labels on, 1 decimal.

### Sheet 9: Line 4 jam trend with reference line (data: `line_daily`)

- **Chart:** line.
- **Columns:** `Sort Date`, continuous **exact date**.
- **Rows:** calculated field `Jams per 1000`:

```
1000 * SUM([Jams]) / SUM([Packages Inducted])
```

- **Filters:** `Line` = `L4`. Right-click it > **Add to Context** (needed for the calculation below).
- Calculated field `Baseline Jams per 1000 (first 30 days)`:

```
1000 * { FIXED [Line] : SUM(IF INT(STR([Day Number])) < 30 THEN [Jams] END) }
     / { FIXED [Line] : SUM(IF INT(STR([Day Number])) < 30 THEN [Packages Inducted] END) }
```

- Drag it to **Detail** and set its aggregation to **Minimum**. Then **Analytics pane > Reference Line > Table**,
  value = `MIN(Baseline ...)`, label "Baseline: <Value>", dashed black line.
- Also **Analytics pane > Trend Line > Linear**.
- Title: "Line 4 jams per 1,000 packages".

### Sheet 10: Line 3 PM change, before and after (data: `line_daily`)

- **Chart:** grouped bar.
- **Columns:** `PM Group`, then `PM Period`. **Rows:** `AVG([Jam Related Downtime Minutes])`.
- **Filters:** `PM Group` excludes `Other lines`.
- **Color:** `PM Period` (Before = `#B5B5B5`, After = `#257DE0`). Labels on, 1 decimal.
- Calculated field `DiD Minutes per Day`:

```
(  { AVG(IF [PM Group] = "Changed PM (L3)" AND [PM Period] = "2 After"  THEN [Jam Related Downtime Minutes] END) }
 - { AVG(IF [PM Group] = "Changed PM (L3)" AND [PM Period] = "1 Before" THEN [Jam Related Downtime Minutes] END) } )
-
(  { AVG(IF [PM Group] = "Control lines" AND [PM Period] = "2 After"  THEN [Jam Related Downtime Minutes] END) }
 - { AVG(IF [PM Group] = "Control lines" AND [PM Period] = "1 Before" THEN [Jam Related Downtime Minutes] END) } )
```

- Make a small text sheet showing `MIN([DiD Minutes per Day])` (about **-24**) and place it above the bars with
  the caption "Change vs control lines, minutes per day".
- Title: "Jam-related downtime per line per day (PM change 2025-11-17)".

### Sheet 11: Control chart (data: `jam_control_chart`)

- **Columns:** `Sort Date`, continuous exact date.
- **Rows:** drag `Jams per 1000` (SUM). Then drag `Upper Control Limit` onto **the same axis** (drop it on the
  left axis until you see two green rulers). Repeat for `Center Line` and `Lower Control Limit`. This creates
  `Measure Values` on one shared axis.
- **Color:** `Measure Names`. Rate = `#257DE0`, limits = `#666666`, center = `#191919`.
- **Path/Line style:** on Color, no markers. To dash the limits, use Tableau's per-measure line pattern if your
  version offers it (Path > Line Pattern); otherwise the grey color is enough.
- **Highlight signals:** calculated field `Signal Point`:

```
IF ATTR([Signal]) = "Above limit" THEN SUM([Jams per 1000]) END
```

  Drag `Signal Point` to the **right** side of Rows, right-click the axis > **Synchronize Axis**, set its Marks
  type to **Circle**, color `#EC4647`, remove `Measure Names` from that card, then hide the right header.
  (A synchronized axis shares one scale, so it is not a misleading dual axis.)
- Title: "u-chart: Line 4 jams per 1,000 packages (limits from first 30 days)".

### Assemble Dashboard 2

Size **Fixed 1200 x 900**, name `Equipment Reliability`. Left column: Sheet 8 (full height). Right column, top to
bottom: Sheet 9, Sheet 11, then Sheet 10 with the DiD text. Add the synthetic-data note.

---

## Publish

1. **File > Save to Tableau Public As...**, sign in, name it `Parcel Sort Hub Throughput and Reliability`.
2. In the browser, open **Settings** for the viz and turn on **Show workbook sheets as tabs**.
3. Copy the link into the Tableau placeholder in `README.md`, and add a screenshot to `docs/img/`.

## Check your numbers

With `Select Sort = All` unless noted. If yours differ, check filters and aggregation first.

| Item | Expected |
|---|---:|
| Total packages | 14.60 M |
| PPLH (All / Night) | 54.4 / 52.5 |
| Availability (All / Night) | 97.34% / 96.79% |
| Downtime minutes (All) | 160,709 |
| Plan attainment (All / Night) | 93.6% / 90.2% |
| Pareto leaders | JAM about 50,056 min, PHOTO_EYE 46,336 |
| Worst asset by downtime | L4-BC, MTBF 1.41 h, MTTR 6.28 min |
| L3 jam minutes per day, before / after | 70.8 / 61.0 |
| Control lines, before / after | 75.3 / 89.5 |
| DiD | about -24 min/day |
| Control chart days above limit | 33 (baseline center 1.59) |

## If you get stuck

| Problem | Fix |
|---|---|
| Dates show as text | In the Data Source tab, click the type icon above the column and pick **Date**. |
| KPI tile shows several numbers | Something is on Rows, Columns or Detail. Remove it. |
| Parameter changes nothing | `Sort Filter` is missing from that sheet's Filters, or was created in the other data source. |
| Cumulative % restarts or reads 100% on each bar | Table calculation direction: set **Compute Using > Table (Across)**, or **Specific Dimensions > Cause**. |
| "Cannot mix aggregate and non-aggregate" | Wrap the dimension in `ATTR()` or `MIN()`, or aggregate every term. |
| `Day Number` formula errors | If `Day Number` is already a number, plain `[Day Number] < 30` also works. |
| Baseline line is missing | The field must be on **Detail** before it appears in the Reference Line list. |
| Control chart lines are stacked or huge | **Analysis > Stack Marks > Off**, and confirm one shared axis. |
| Dashboard looks cramped | Hide sheet titles and legends you do not need; use Layout > Outer Padding 8. |
| Sheet is blank after filtering | Remove the date filter and add it back; check no filter is set to an empty list. |
