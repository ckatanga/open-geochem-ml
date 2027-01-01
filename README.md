# Open Geochem ML

[![Geochemistry checks](https://github.com/ckatanga/open-geochem-ml/actions/workflows/ci.yml/badge.svg)](https://github.com/ckatanga/open-geochem-ml/actions/workflows/ci.yml)

**What should an exploration model learn from a copper assay reported as `>10000 ppm`?**

The laboratory has established a lower bound of 1% copper. Recording that result as exactly 1% makes very different intervals look identical. This Python pipeline preserves the original reading, checks lab controls and selects a compatible follow-up assay when one exists.

The result is a traceable dataset for exploration analysis, and a baseline model scored on drillholes it has never seen. It does not predict a discovery or estimate drilling savings.

[Luswishi Dome, Zambia](docs/real-data-test.md) · [Real-data results](docs/real-data-results.md) · [Run the example](#run-the-example) · [Input and export guide](docs/USAGE.md) · [Benchmark data](examples/synthetic/copper-benchmark.csv) · [Geological review checklist](docs/trust-checklist.md)

## Results on real drillholes

Babbitt is a copper-nickel deposit in Minnesota with 390 assayed holes and 23,685 copper intervals in public files.

| Question | Result |
|---|---|
| What does recording 1% as the maximum lose? | 5.8% of the contained copper, and a median 18% of grade on the 1,217 intervals above 1% |
| Can a model rank ore in unseen holes? | Average precision 0.491, against 0.452 for inverse distance and 0.294 for guessing |
| What if intervals are split at random instead? | The same model appears to score 0.749. That is leakage |

The model's gain is small but holds up between existing holes. Stepping out 500 m, it is not proven. The [full results](docs/real-data-results.md) give confidence intervals, real duplicate precision from the Kola survey, and what remains untested.

## Follow one drill interval

For sample **SYN_0012**, the primary lab file reports a value above its measuring range. A second assay measures the grade directly.

| Evidence | Reported copper | How the pipeline uses it |
|---|---:|---|
| [Four-acid assay](examples/synthetic/JOB1_four_acid.csv) | >10,000 ppm | Keeps the qualifier and original unit |
| [Ore-grade assay](examples/synthetic/JOB3_ore_grade.csv) | 1.532% | Selects 15,320 ppm because it satisfies the lower bound |
| [Synthetic reference](examples/synthetic/truth.csv) | 15,490.93 ppm | Scores the result after selection |

## The synthetic benchmark

I tested four lab files against **240 synthetic drill intervals across 12 holes**. Of the 28 intervals with a known copper grade above 1%, 27 have an ore-grade follow-up. The remaining interval uses the primary measurement. The reference grades are withheld from the selection rules.

![Copper grades for 28 synthetic intervals. The resolved assays track the known values. Capping at 1% obscures grades approaching 6%.](docs/copper-grades.svg)

| Treatment of those 28 intervals | Median absolute percentage error | Mean copper grade |
|---|---:|---:|
| Cap results at 10,000 ppm | 46.5% | 1.00% |
| Resolve by analytical method and range | 0.8% | 2.19% |
| Known synthetic grades | — | 2.19% |

Read the 0.8% with care. The synthetic ore-grade assays were generated with about 1% measurement noise, so that figure mostly reflects the assumption built into the data. The benchmark shows that the selection rules pick the right assay; it does not measure how accurate a real laboratory is. The 46.5% for capping depends on how rich the synthetic ore is. On real Babbitt grades the same mistake costs 18%.

The improvement depends on having a suitable second measurement. An unresolved over-range result remains a lower bound. No public dataset with over-range copper, follow-up assays and lab controls has been found yet, so method selection is proven only on synthetic data.

## Field data from Luswishi Dome, Zambia

The laboratory reported three samples below 50 ppm copper oxide and one at exactly 50 ppm. Dropping the `<` would make all four look identical. The [Luswishi example](docs/real-data-test.md) preserves each qualifier and traces the reading back to its workbook cell, hole and depth.

| Published inputs | Import result |
|---|---|
| 19 drill collars and 270 log intervals | [Map the collars](examples/luswishi/collars.geojson) and [review the two unresolved log IDs](examples/luswishi/log_review.csv) |
| 6 selected rocks from 4 holes | [Inspect CuO results](examples/luswishi/cuo.csv) among 102 whole-rock determinations |
| Mineral chemistry and garnet profiles | 3,158 readings kept apart from whole-rock chemistry |

After installing the development dependencies, run `python examples/run_luswishi.py`. The [audit](examples/luswishi/summary.json) records the assumed UTM zone, gaps, overlaps and unavailable laboratory controls. The study tests real data handling. It provides no evidence of drilling savings.

Data from [Sakuwaha, Takeshita and Ahmed (2021)](https://doi.org/10.17632/bdtfd4ksrr.1), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

## Run the example

Use Python 3.10 or later in a clean virtual environment. The automated checks run on 3.10, 3.12 and 3.13. On Windows, create it with `py -3.12 -m venv .venv` and activate it with `.\.venv\Scripts\Activate.ps1`. On macOS or Linux, use `python3.12 -m venv .venv` and `source .venv/bin/activate`.

```bash
python -m pip install -e ".[dev]"
python examples/verify_demo.py
python examples/run_demo.py
geochem-ml trace SYN_0012 --element Cu --db output/demo.duckdb
python -m pytest -q
```

The [benchmark check](examples/verify_demo.py) parses 1,136 assay records, runs 28 control checks and compares the chosen grades with the saved benchmark. It needs only NumPy, pandas and Pydantic 2, so it also runs before the full install with `PYTHONPATH=src python examples/verify_demo.py`.

**One failed control is intentional.** The synthetic blank `JOB2_BLK` contains 240 ppm copper against a 10 ppm limit. The QA/QC command exits with code 2. The demo expects this. The default export leaves out the failed batch, so copper covers 120 of 240 intervals. Follow-up assays for the same samples are withheld too: they cover only the richest intervals, and keeping them alone would raise the mean grade of those holes sevenfold. A separate diagnostic file keeps the failed assays with `--failed-qaqc warn`, only to reproduce the benchmark above. `--failed-qaqc require-pass` also leaves out batches without a passing control.

## Inspect the output

The full demo rebuilds its own database in `output/`. Keep your own project database outside that directory.

| Output | What to inspect |
|---|---|
| `demo.duckdb` | Raw assays, units, method priorities, samples and quality controls |
| `features.parquet` | One row per interval, coordinates, grades, qualifiers and validation groups. Failed batches and conflicts are left out |
| `features_diagnostic.parquet` | Benchmark only. Keeps the deliberately failed batch |
| `features.decisions.csv` | Which method and batch supplied each value, and why |
| `features.audit.json` | Coverage, missing controls, failures and warnings |
| `Cu_ppm_qaqc` and similar columns | Whether each value comes from a batch that `passed`, `failed` or was `not_checked` |
| `features_clr.parquet` | Centred log-ratio features for complete rows in the selected element set |

The code separates [parsing](src/open_geochem_ml/generic_csv.py), [quality control](src/open_geochem_ml/checks.py), [duplicate precision](src/open_geochem_ml/precision.py), [method selection](src/open_geochem_ml/resolve.py), [downhole surveys](src/open_geochem_ml/desurvey.py), [storage and export](src/open_geochem_ml/duckdb_store.py), [compositional transforms](src/open_geochem_ml/compositional.py) and [the baseline model](src/open_geochem_ml/baseline.py).

## Quality control

Standards pass within 3 certified standard deviations, and a result beyond 2 SD is flagged so drift shows before it fails. Duplicates are judged against a relative limit plus an allowance of two detection limits, so pairs near detection are not failed on noise while high-grade pairs keep the full relative limit. `geochem-ml precision` reports how precision changes with grade: the half absolute relative difference (HARD) in grade bins, and a Thompson–Howarth fit of `sd = s0 + k × grade`. The [guide](docs/USAGE.md#qaqc-rules) lists the defaults, which need review for each project.

A failed standard or blank fails its batch. Pulp duplicates fail it only as a set: at least 10 pairs, with fewer than 90% inside the limit. Field duplicates are reported but never fail a batch, because they mostly measure uneven ground. Results that contradict each other are left out of the features and kept in the decisions file. A clean re-assay replaces a failed result and is never averaged with it.

## Copperbelt copper

`TCu` is read as total copper. `ASCu` is stored separately as `CuAS`, never merged with it, and the export adds `Cu_acid_soluble_ratio`: near 1 in oxide ore, near 0 in sulphide. More acid-soluble than total copper raises a warning.

## Before modelling a prospect

Split drilling data by hole using `cv_group`. Random interval splits put adjacent measurements from the same hole into both training and validation. Load downhole surveys with `--surveys` to place each interval in 3D; holes without one are treated as vertical and reported.

```bash
geochem-ml model features.parquet --target Cu_ppm --cutoff 5000
```

The copper benchmark is synthetic. Luswishi uses [published tables](examples/luswishi/README.md) kept in this repository. Babbitt and Kola are downloaded by their scripts. The [public data notes](docs/public-data.md) outline ways to test other datasets. The method rankings and control limits need geological review for each project.

## Project layout

| Folder | Contents |
|---|---|
| `src/open_geochem_ml/` | The package and the `geochem-ml` command |
| `tests/` | Unit and end-to-end tests |
| `examples/` | The synthetic benchmark, Luswishi case study, Babbitt and Kola runs, and a table inspector |
| `docs/` | Luswishi and other real-data results, usage guide, review checklist and public data notes |

The [workflow](.github/workflows/ci.yml) lints, runs the benchmark check, the tests, the full demo and all three real-data studies on every push.

Built with AI coding assistance (Claude), as the commit history shows.

**Chiyangi Katanga** · Zambia · [MIT licence for code](LICENSE)
