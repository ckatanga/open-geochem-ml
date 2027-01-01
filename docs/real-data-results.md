# Results on real data

This page covers two public datasets. The third, [Luswishi Dome in Zambia](real-data-test.md), has its own page. Both scripts here download pinned files, check their hashes and rebuild every number below. The data is not copied into this repository.

```bash
python -m pip install -e ".[real-data]"
python examples/real_babbitt.py
python examples/real_kola_qaqc.py
```

## Babbitt: 390 real drillholes

Copper-nickel sulphide deposit in the Duluth Complex, Minnesota. Files come from the [PyGSLIB tutorial](https://github.com/opengeostat/pygslib) (MIT licence). The run loads 23,690 intervals and 70,669 copper, nickel and sulphur assays, with downhole surveys. 23,685 intervals have copper.

### Does the evidence record hold at this size?

All 71,070 lab cells, including 401 blanks, pass the five [conformance levels](../SPEC.md#conformance), and every decision is reproduced from the record alone. The source cells are checked against the CSV that the script prepares from the download, where 32-bit rounding is removed, not against an original lab certificate. None is public for this deposit.

### How much does a 1% cap lose?

These are real grades with a simulated upper limit, because the source has no over-range codes.

| Measure, copper | Result |
|---|---:|
| Intervals above 1% | 1,217 (5.1%) |
| Highest grade | 24.4% |
| Median error on those intervals if capped | 18.0% |
| Contained copper lost across the deposit | 5.8% |

The synthetic demo reports 46.5% for the same mistake. Its ore is richer than Babbitt's, so the real figure is the better guide for a deposit of this kind. A richer deposit would lose more.

### Can a model find ore in holes it has not seen?

Target: intervals at or above 0.5% copper, 29.4% of the total. The model is gradient boosting on position and nearby training grades. Nickel and sulphur from the same interval are not used, because they arrive in the same certificate as the copper. Average precision for a random guess is 0.294.

| Held out | Best inverse distance | Model | Gain (95% interval) | Ore in top-scored 10% |
|---|---:|---:|---:|---:|
| Random intervals (**leaks, do not quote**) | 0.718 | 0.749 |  | 29% |
| Whole holes | 0.452 | 0.491 | +0.039 (+0.021 to +0.056) | 21% |
| Whole 500 m blocks | 0.412 | 0.436 | +0.024 (-0.005 to +0.053) | 18% |

Scores are averages over five random assignments of holes or blocks to folds.

- **The random split is misleading.** It scores 0.749 where the honest figure is 0.491, because neighbouring intervals sit on both sides.
- **Between existing holes, the gain is small but real.** The 95% interval excludes zero. The model finds about twice as much ore as chance in the top 10%. This is a baseline, not a targeting tool.
- **Stepping out 500 m, the gain is not proven.** The interval includes zero, so inverse distance may do as well.
- **It works inside a drilled deposit.** Nothing here shows that it can find a new one.

### Limits of this dataset

- It has no standards, blanks or duplicates. The export says so, and every value is marked `not_checked`.
- A third of the logged intervals have no assay. Unsampled rock is usually judged barren, so the ore share is overstated.
- Units (feet, percent) and the coordinate system (Minnesota State Plane North, NAD27) are inferred. The points fall at Babbitt under that system.
- Neither kriging nor geological logs were tried. Either could beat this model.

## Kola: real duplicates and standards

Soil survey by the geological surveys of Finland and Norway with the Central Kola Expedition, 1993 to 1998. Files come from the [StatDA package](https://github.com/cran/StatDA) (GPL-3).

| Element | Analytical pairs within 5% HARD (52) | Field pairs within 15% HARD (49) | Precision at high grade (2k) | Spread of project standard (RSD, 52 results) |
|---|---:|---:|---:|---:|
| Cu | 83% | 71% | 4.0% | 6.7% |
| Ni | 81% | 88% | 1.7% | 4.9% |
| Co | 73% | 90% | 4.3% | 12.1% |
| Zn | 77% | 90% | 2.8% | 7.5% |
| Cr | 77% | 92% | 4.7% | 8.3% |
| Fe | 75% | 94% | 5.7% | 6.6% |

- **The default pulp limit is strict.** No element in this professional survey reaches 90% of analytical pairs within 5%. Set limits for your own element, grade range and laboratory.
- **Field pairs for copper vary far more than analytical pairs.** Ground variation, not the laboratory, sets the limit on this survey.
- The Thompson–Howarth fits use 52 pairs in four groups, so treat them as rough.
- The package gives no certified values. These runs measure precision and drift, not accuracy.

## Still not tested

No public dataset was found with over-range copper, ore-grade follow-ups **and** laboratory controls. Method resolution is therefore still proven only on synthetic data and unit tests. A company drill database would settle it.
