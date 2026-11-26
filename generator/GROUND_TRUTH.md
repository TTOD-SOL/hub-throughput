# Ground truth: effects planted in the synthetic data

The analysis code never reads this file. It has to recover these effects from the data alone.
Only `tests/test_findings.py` reads the JSON block below and compares it with what the analysis found.

| # | Planted effect | Mechanism in `generate.py` |
|---|----------------|----------------------------|
| 1 | Night sort repairs take 35-45% longer than Day | Fewer maintenance techs: duration multiplier `(1 + 6.8 / techs) / (1 + 6.8 / 5)`; Night runs 3 techs, Day 5 |
| 2 | Line 4 gearbox is degrading | Line 4 jam rate climbs linearly to 1.8x; gearbox minor stops climb to 3.5x |
| 3 | Photo-eye faults follow dust / low humidity | Rate multiplier rises with `dust_index` above 40 and humidity below 40%; faults are short |
| 4 | Line 3 PM change at day 70 cuts jam-related downtime | Belt tracking weekly to twice weekly; Line 3 jam and belt-tracking rates x0.72. Lines 1-2 unchanged |
| 5 | Throughput depends on volume, induct headcount, downtime | `0.9 * volume + 14 * (38 * hc - hc^2 / 2) - 12 * downtime_min + sort offset + noise` |
| - | Dirty records | Exact and re-logged duplicate events, `end_ts` before `start_ts`, null `cause_code` |

Notes:
- Day numbers are zero-based: day 0 is 2025-09-08, day 70 is 2025-11-17. Peak season starts after the
  intervention, so a plain before/after comparison on Line 3 is confounded by volume.
- Expected regression terms: volume 0.9, headcount 532 per person, headcount squared -7, downtime -12.
  The headcount curve flattens at 38 inductors.

## Machine-readable values and tolerances

```json
{
  "night_day_mttr_ratio": {"min": 1.30, "max": 1.50},
  "line4": {"line": "L4", "min_end_to_start_jam_ratio": 1.45, "max_end_to_start_jam_ratio": 2.15},
  "photo_eye": {"top_by_count": "PHOTO_EYE", "min_dust_correlation": 0.30},
  "line3_intervention": {"line": "L3", "start_date": "2025-11-17", "min_reduction": 0.18, "max_reduction": 0.38},
  "throughput": {
    "volume": {"true": 0.9, "tol": 0.05},
    "induct_hc_marginal_at_24": {"true": 196, "tol": 70},
    "induct_hc_squared": {"true": -7, "tol": 5},
    "downtime_min": {"true": -12, "tol": 4}
  }
}
```
