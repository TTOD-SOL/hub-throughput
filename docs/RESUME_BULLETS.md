# Resume bullets and interview prep

Every number comes from this repo's **synthetic** data and simulation. Keep the words "synthetic" and
"simulated" when you use them; none of these are results at an employer.

## Resume bullets

- Built an end-to-end BI pipeline on synthetic parcel-hub data (120 days, 31K downtime events) with dbt and
  DuckDB: **16 models, 61 data tests**, 35 pytest tests and GitHub Actions CI/CD publishing a live report.
- Applied Welch ANOVA with Tukey HSD, multiple regression and difference-in-differences to show Night repairs
  ran **45% longer** than Day and a PM schedule change cut jam-related downtime **28%** (95% CI 17-37%)
  against control lines.
- Modeled a sort line in SimPy (checks within **8.7%** of the data, including held-out peak days) and compared
  four maintenance and staffing options across 300 replications each, with 95% intervals.
- Recommended a PM change with **simulated** benefit of about **$415K/year for $10K** (payback under 1 month;
  39x ROI, **24x conservative**) under stated cost assumptions, plus a staged rollout to verify it.

## 60-second walkthrough

> I'm a maintenance technician, so I know why belts stop. I wanted to show what those stops cost and which fix is
> worth paying for. I generated 120 days of synthetic sort-hub data with some dirty records, then modeled it
> in dbt and DuckDB with tests at every layer. The statistics found three things: Night repairs take 45% longer
> than Day, Line 4's jam rate nearly doubled, and a belt-tracking PM change on Line 3 cut jam downtime 28%.
> That last one needed difference-in-differences, because peak season started at the same time and a simple
> before-and-after missed most of the effect. I then built a SimPy model to test four options before spending
> money, and priced them. The PM change wins: about ten thousand dollars for a simulated four hundred thousand a
> year. The catch is that it assumes the effect carries to other lines, so I quote the conservative return and
> recommend rolling it out two lines at a time with controls.

## Likely interview questions

### 1. Why difference-in-differences instead of just a t-test?
The change landed on day 70, right before peak. Volume pushed jam downtime up on the unchanged lines (about 75
to 89 minutes per day on Lines 1-2) while Line 3 fell from 71 to 61. A t-test on Line 3 alone shows about -10
minutes (p = 0.04). Subtracting the controls' movement gives -24 minutes (95% CI -35 to -13), or -28%. DiD
assumes the lines would have moved together without the change, so I tested the pre-period for drift (no
significant trend) and ran a placebo date (no false effect). Neither proves the assumption; randomizing which
lines get the change next would be stronger.

### 2. How did you validate the simulation?
Each sort has two calibrated values: a capacity factor so typical-day throughput matches, and a stop-impact
share so a downtime minute costs what the regression says (about 12 packages). Peak days were held out. On
numbers that were not calibration targets, the largest error was 8.7%. I also say what that does not prove:
failure rates are fitted on all days, so matching downtime shows the model reproduces the process, not that it
forecasts. My first two designs failed, one by calibrating to its limit and one by letting queues recover nearly
every stop, and both are written up in the decision log.

### 3. Your regression has an R-squared of 0.99. Is that suspicious?
It would be on real data. Here the data is synthetic with a known structure, and volume differs widely between
sorts and seasons, which explains most of the variance. The residual standard deviation, about 815 packages per
sort, is the better measure of precision. I also checked residual plots, VIF and heteroskedasticity (robust
errors), and used planned rather than inducted volume so an outcome was not used as a predictor. On real data I
would expect a much lower fit and would worry about omitted variables such as package mix.

### 4. How did you handle dirty data?
All repairs happen in one staging model and nothing disappears silently: duplicates (same asset, start and end)
are removed, reversed timestamps are swapped and flagged, and missing cause codes become `UNKNOWN`, not a guess.
A cleaning log counts every rule, and a test checks that raw rows equal clean rows plus removed rows. Separate
checks measure each effect straight from the raw files and compare it with the analysis.

### 5. How much do you trust the 39x ROI?
Not as a headline. It assumes the Line 3 effect transfers to five other lines and rests on cost assumptions I
chose. At the weak end of Line 3's confidence interval it is 24x, and 11x if costs and values are also 30%
against it. That interval says nothing certain about other lines: if nothing transfers, the money is lost. It
breaks even at a small share of the projected benefit, so I would start it, on two lines, with controls, and
about a month of data on each side of the change before extending it.
