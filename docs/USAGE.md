# Geochemistry input and export guide

[Project overview](../README.md) · [Synthetic example](../examples/run_demo.py) · [Sample files](../examples/synthetic/samples.csv)

## Use your own data

```bash
geochem-ml ingest --db my.duckdb --samples samples.csv --methods methods.csv --crms crms.csv --blank-limits blank_limits.csv
geochem-ml ingest --db my.duckdb --assays lab.csv --batch-id JOB_001 --method ME-MS61
geochem-ml qaqc --db my.duckdb
geochem-ml precision --db my.duckdb --element Cu --edges 100,1000,10000
geochem-ml export features.parquet --db my.duckdb --project MY_PROJECT
geochem-ml transform features.parquet features_clr.parquet --elements "Cu_ppm,Co_ppm,Fe_ppm" --missing drop
geochem-ml trace SAMPLE_001 --element Cu --db my.duckdb
```

Use the headers in [samples.csv](../examples/synthetic/samples.csv), [methods.csv](../examples/synthetic/methods.csv) and [the assay example](../examples/synthetic/JOB1_four_acid.csv). For tables copied from papers or data repositories, run [the table inspector](../examples/inspect_lab_table.py) first. `qaqc` exits with code 2 if any check fails, so it can stop a script.

Accepted assay headers include `Cu_ppm`, `Cu ppm`, `Cu (ppm)`, `CU_PPM`, `ME-MS61_Cu_ppm` and `Au-AA23 Au ppm`. A method in the header overrides `--method`. Columns that are not loaded are always listed.

Sample IDs are globally unique within a database. Prefix sample IDs with the project code (including parent IDs and IDs in laboratory files), or maintain separate databases. Reassigning an existing sample ID to another project is rejected before writing any sample metadata. Method and batch identifiers must also be globally unique for distinct lab methods and jobs.

## How a value is chosen

1. Uncensored repeats from the same method are averaged.
2. The method with the lowest `rank_priority` wins.
3. If that result is over-range (`>10000`) or below detection (`<5`), a lower-ranked method takes over when it measured a consistent value.
4. Incompatible lower and upper bounds, or measured values that contradict a reported bound, are flagged as `CONFLICT`. Values within 10% of a bound, the pulp duplicate limit, count as noise. A `<` from a partial digest (`is_near_total` false) is set aside when a near-total method returned a measured or over-range value, because partial digests normally read lower. Conflicting values are excluded from features by default; the decisions file preserves them for review. Only for diagnosis, use `--conflicts warn` to retain them. Different digestion methods may not be comparable: a flag calls for geological review, not a conclusion that either certificate is wrong.
5. If competing methods have no distinct rank, the export stops.

## What the export writes

| File | Contents |
|---|---|
| `features.parquet` | One row per sample. Each element has `Cu_ppm`, `Cu_ppm_qual` (`=`, `<` or `>`) and `Cu_ppm_dl` |
| `features.decisions.csv` | The chosen lab result, method, batch, reason and inclusion flag for every resolved value (including quarantined conflicts) |
| `features.audit.json` | Coverage, methods used, QA/QC totals and warnings |

Rows are sorted along a Hilbert curve with a bounding-box column, so readers can filter by area.

`cv_group` is the hole ID for drilling and a grid cell of about 1 km for surface samples. **Keep each group on one side of a train/test split.** Neighbouring samples are alike, so a random split makes a model look better than it is.

## QA/QC rules

| Check | Default limit |
|---|---|
| Reference material | Within 3 certified standard deviations. Beyond 2 SD it passes with a warning |
| Blank | The value in `blank_limits.csv`, or 5 times the observed detection limit. A `<` blank needs a loaded limit |
| Field duplicate | 30% relative difference, plus 2 detection limits when one is known |
| Pulp duplicate | 10% relative difference, plus 2 detection limits when one is known |

The observed detection limit is the lowest `<` value for the same batch, method and element, or for any batch of that method when the batch has none. A censored blank can pass only when its upper bound is at or below a limit in `blank_limits.csv`; its own detection limit proves nothing. An overlapping bound is inconclusive; an over-range blank fails only when its lower bound already rules out compliance. Identical censored duplicate results do not establish precision. When no detection limit is known, duplicates use the relative limit alone.

### Precision by grade

`geochem-ml precision` uses uncensored duplicate pairs only.

| Output | Default |
|---|---|
| HARD, `abs(a - b) / (a + b)`, by grade bin | Bins of equal size, or `--edges` in ppm. A bin passes when 90% of pairs are within half the relative limit above (5% for pulps, 15% for field duplicates). Bins with fewer than 10 pairs are not judged |
| Thompson–Howarth fit | Groups of 11 pairs sorted by grade. The median absolute difference × 1.048 estimates the standard deviation of each group. A line weighted by 1/grade gives `s0` and `k`. Needs at least 50 pairs. Precision at high grade is `2k` |

The command exits with code 2 if a judged bin fails. The 2 SD rule flags single results; it does not yet apply rules on consecutive standards, because analysis order is not recorded.

These defaults are starting points. Review missing and ungraded controls separately. A batch with no applicable standard or duplicate parent can lack a check. Standards, blanks and duplicates stay out of the feature table. Assays are excluded by default when a standard or blank fails for that batch, method and element. A failed duplicate is reported but does not remove the batch, because it can reflect uneven mineralization rather than the laboratory. Excluding a batch can bias the remaining grades, for example when its ore-grade re-assays survive from another job: the export warns when the mean or median moves by more than 10%, and `grade_shift` in the audit gives the figures. Unverified or inconclusive controls are reported separately at the batch/element/method level. For stricter analysis use `--failed-qaqc require-pass` to exclude those and failed duplicates too. This requires at least one passing control, not a complete project-approved control program; obtain a geologist’s sign-off. For diagnostic review only, `--failed-qaqc warn` retains failed assays. The audit records how many assays were excluded.

## Transforms

Below-detection values are replaced using each sample's own limit. CLR needs the same elements in every row, so incomplete rows stop the run unless you choose `--missing drop`. Reported concentrations are left untouched. Only the `_clr` columns use replaced values.

## Limits

- Drill samples share the collar location. There is no downhole survey correction, so deviated holes are misplaced at depth.
- Coordinates must already be WGS84 latitude and longitude.
- Oxides and elements (`Fe2O3`, `Fe`) stay as separate columns.
- Remaining over-range values are minimums. They are flagged, not estimated.
- Databases from version 0.1 must be rebuilt from the original lab files.

More: [public data to test with](public-data.md), [the real-data test plan](real-data-test.md) and [what a geologist should check](trust-checklist.md).

## Tests

```bash
python -m pytest -q
python -m ruff check .
python examples/verify_demo.py
```

MIT License. See [LICENSE](../LICENSE).
