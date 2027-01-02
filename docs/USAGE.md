# Geochemistry input and export guide

[Project overview](../README.md) · [Synthetic example](../examples/run_demo.py) · [Sample files](../examples/synthetic/samples.csv)

## Use your own data

```bash
geochem-ml ingest --db my.duckdb --samples samples.csv --methods methods.csv --crms crms.csv --blank-limits blank_limits.csv --surveys surveys.csv
geochem-ml ingest --db my.duckdb --assays lab.csv --batch-id JOB_001 --method ME-MS61
geochem-ml qaqc --db my.duckdb
geochem-ml precision --db my.duckdb --element Cu --edges 100,1000,10000
geochem-ml export features.parquet --db my.duckdb --project MY_PROJECT
geochem-ml record my-record --db my.duckdb --project MY_PROJECT
geochem-ml validate my-record --sources lab-files/
geochem-ml transform features.parquet features_clr.parquet --elements "Cu_ppm,Co_ppm,Fe_ppm" --missing drop
geochem-ml model features.parquet --target Cu_ppm --cutoff 5000
geochem-ml trace SAMPLE_001 --element Cu --db my.duckdb
```

Use the headers in [samples.csv](../examples/synthetic/samples.csv), [methods.csv](../examples/synthetic/methods.csv) and [the assay example](../examples/synthetic/JOB1_four_acid.csv). For tables copied from papers or data repositories, run [the table inspector](../examples/inspect_lab_table.py) first. `qaqc` exits with code 2 if any batch fails, so it can stop a script.

`surveys.csv` needs `hole_id`, `depth_m`, `azimuth_deg` and `dip_deg`. Dip is negative downwards, so a vertical hole is -90. Sample IDs must be unique across the database; loading one under a second project is refused. Hole IDs must be unique too, and that is not checked.

Accepted assay headers include `Cu_ppm`, `Cu ppm`, `Cu (ppm)`, `CU_PPM`, `ME-MS61_Cu_ppm`, `Cu_ME-ICP61_ppm` and `Au-AA23 Au ppm`. `TCu_%` is total copper and is stored as `Cu`. `ASCu_%` is acid-soluble copper and is stored as `CuAS`. A method in the header overrides `--method`. Columns that are not loaded are always listed.

## Excel workbooks

Workbooks differ, so a small JSON file declares the layout: which sheet, rows, units, limits and methods, and what each code means.

```bash
geochem-ml ingest --db my.duckdb --assays lab.xlsx --layout my-layout.json
```

See the [Zambian layouts](../examples/zambia/layouts). The layout declares how to interpret codes such as `nd`. Excel support needs `pip install -e ".[excel]"`.

For a full L0 check, keep a separately reviewed [workbook-scope.json](../examples/zambia/source/workbook-scope.json) in the directory passed to `--sources`. Copy the structure and enter the original file name, SHA-256, project, sheet names, inclusive Excel ranges, optional spacer rows and expected counts. Include blanks within the assay ranges. Use a dedicated folder for each set of sources. The ranges must cover exactly the cells expected in this record. A workbook without a checklist can be compared for changed values, but its completeness remains untested. With `--sources`, the CLI returns exit code 2 if L0 fails or cannot verify coverage.

## Lab results are permanent

Loading the same file twice changes nothing. Loading different results under a batch that is already stored is refused, and nothing is loaded. Give a corrected certificate its own batch ID:

```bash
geochem-ml ingest --db my.duckdb --assays corrected.csv --batch-id JOB_001-R1 --method ME-MS61 --supersedes JOB_001
```

Both stay in the database. The corrected results are used, and the old ones are marked `superseded`. Results the new file does not repeat stay in use.

Blank cells, lab codes such as `NSS`, and text that cannot be read safely (`-0.5`, `1,250`, `bdl`) are kept as evidence with no value.

## Use your own rules

Every limit and default below belongs to a policy. Print the built-in one, save it, give it your own `id` and `version`, and change what you need:

```bash
geochem-ml policy > my-policy.json
geochem-ml export features.parquet --db my.duckdb --policy my-policy.json
```

`qaqc`, `precision`, `export` and `record` all accept `--policy`. The name and full rules are written into the output. A changed policy cannot keep the name `default`.

## How a value is chosen

1. A result from a failed batch gives way to a re-assay by the same method. They are never averaged.
2. Uncensored repeats from the same method are averaged. Repeats that straddle the upper limit (`9950` and `>10000`) stay a lower bound.
3. The method with the lowest `rank_priority` wins.
4. If that result is over-range (`>10000`) or below detection (`<5`), a lower-ranked method takes over when it measured a consistent value.
5. Results that contradict a reported bound are marked `CONFLICT` and left out of the features. The decisions file keeps them, and `--conflicts warn` retains them for diagnosis. Values within 10% of a bound count as noise. A `<` from a partial digest (`is_near_total` false) is set aside when a near-total method measured the sample. A flag calls for review; it does not say which certificate is wrong.
6. If competing methods have no distinct rank, the export stops.

A portable XRF reading never overrules a laboratory result. It is used only where there is none, and the export says how many values depend on it.

## Signs of lost or altered results

Screens raise flags for a person to check. They never remove a value.

| Flag | What it means |
|---|---|
| `possible_lost_over_range` | The cell is blank, but another method reads higher than in any sample measured both ways |
| `below_own_limit` | A "measured" value is under the limit its own batch reports, often half of it |
| `possible_mill_contamination` | Cobalt alongside at least 50 ppm tungsten. Check sample preparation and controls before attributing a cause |

## What the export writes

| File | Contents |
|---|---|
| `features.parquet` | One row per sample. For copper, `Cu_ppm`, `Cu_ppm_qual`, `Cu_ppm_dl`, `Cu_ppm_qaqc`, `Cu_ppm_method`, `Cu_ppm_batch` and `Cu_ppm_result_ids`. Each element follows the same pattern. Drill intervals have `mid_elev_m` |
| `features.decisions.csv` | The chosen lab result, method, batch, reason and `included_in_features` for every value, conflicts included |
| `features.audit.json` | Coverage, methods used, QA/QC totals and warnings |

If an element uses several methods, the export warns and the baseline model requires a choice. For example, use `geochem-ml model features.parquet --target Cu_ppm --cutoff 5000 --target-method ME-MS61` to include only selected results from that method. The filter applies before splitting the data or building neighbour features. Older files without a method column cannot be checked for mixing. Re-export them for a traceable comparison.

Rows are sorted along a Hilbert curve with a bounding-box column, so readers can filter by area.

`cv_group` is the hole ID for drilling and a grid cell of about 1 km for surface samples. **Keep each group on one side of a train/test split.** Neighbouring samples are alike, so a random split makes a model look better than it is.

## QA/QC rules

| Check | Default limit |
|---|---|
| Reference material | Within 3 certified standard deviations. Beyond 2 SD it passes with a warning |
| Blank | The value in `blank_limits.csv`, or 5 times the observed detection limit. A `<` blank passes only against a loaded limit |
| Field duplicate | 30% relative difference, plus 2 detection limits when one is known |
| Pulp duplicate | 10% relative difference, plus 2 detection limits when one is known |

The detection limit is the lowest `<` value for the same batch, method and element, or for any batch of that method when the batch has none. Duplicates where either result is censored are not judged.

### Precision by grade

`geochem-ml precision` uses uncensored duplicate pairs only.

| Output | Default |
|---|---|
| HARD, `abs(a - b) / (a + b)`, by grade bin | Bins of equal size, or `--edges` in ppm. A bin passes when 90% of pairs are within half the relative limit above (5% for pulps, 15% for field duplicates). Bins with fewer than 10 pairs are not judged |
| Thompson–Howarth fit | Groups of 11 pairs sorted by grade. The median absolute difference × 1.048 estimates the standard deviation of each group. A line weighted by 1/grade gives `s0` and `k`. Needs at least 50 pairs. Precision at high grade is `2k` |

The command exits with code 2 if a judged bin fails. The 2 SD rule flags single results; it does not yet apply rules on consecutive standards, because analysis order is not recorded.

These defaults are starting points. Review missing and ungraded controls separately. A batch with no applicable standard or duplicate parent can lack a check. Standards, blanks and duplicates stay out of the feature table.

A failed standard or blank fails the batch for that element and method. Pulp duplicates fail it only as a set of at least 10 pairs with fewer than 90% passing. Field duplicates never fail it, because they mostly measure uneven ground. On the real [Kola data](real-data-results.md), 83% of analytical copper pairs but only 71% of field pairs fall within their limits, although the field limit is three times wider. Failed pairs are always listed for review.

| `--failed-qaqc` | What is left out |
|---|---|
| `exclude` (default) | Assays from failed batches |
| `require-pass` | Also batches with no passing control, an inconclusive control, or failed duplicates |
| `warn` | Nothing. For diagnosis only |

Leaving out a batch also withholds results from lower-ranked methods for those samples. Follow-ups are ordered for selected grades, so keeping only them would bias the batch. The export warns when exclusions move the mean or median grade by more than 10%, and when only part of a failed batch was re-assayed. `grade_shift` in the audit gives the figures. A passing control is not an approved control program: get a geologist's sign-off.

## Transforms

Below-detection values are replaced using each sample's own limit. CLR needs the same elements in every row, so incomplete rows stop the run unless you choose `--missing drop`. Reported concentrations are left untouched. Only the `_clr` columns use replaced values.

## Baseline model

`geochem-ml model` ranks intervals by their chance of reaching the cutoff. It uses position and the grades of nearby training holes, and compares itself with inverse distance. Scores are given for held-out holes (infill drilling) and held-out blocks (step-out drilling). The random split is printed only to show leakage. It needs `pip install -e ".[ml]"`.

## Limits

- Holes without a downhole survey are treated as vertical. Azimuths are taken as true north.
- Coordinates must already be WGS84 latitude and longitude.
- Oxides and elements (`Fe2O3`, `Fe`) stay as separate columns.
- Remaining over-range values are minimums. They are flagged, not estimated.
- Databases from version 0.1 must be rebuilt from the original lab files.

More: [public data to test with](public-data.md), [real-data results](real-data-results.md) and [what a geologist should check](trust-checklist.md).

## Tests

```bash
python -m pytest -q
python -m ruff check .
python examples/verify_demo.py
```

MIT License. See [LICENSE](../LICENSE).
