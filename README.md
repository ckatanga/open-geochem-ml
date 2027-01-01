# Open Geochem ML

[![Geochemistry checks](https://github.com/ckatanga/open-geochem-ml/actions/workflows/ci.yml/badge.svg)](https://github.com/ckatanga/open-geochem-ml/actions/workflows/ci.yml)

**What should an exploration model learn from a copper assay reported as `>10000 ppm`?**

The laboratory has established a lower bound of 1% copper. Recording that result as exactly 1% makes very different intervals look identical. I built a Python pipeline that preserves the original reading, checks lab controls and selects a compatible follow-up assay when one exists.

The result is a traceable dataset for exploration analysis. The pipeline stops at feature preparation. It does not predict a discovery or estimate drilling savings.

[Luswishi Dome, Zambia](docs/real-data-test.md) · [Run the example](#run-the-example) · [Input and export guide](docs/USAGE.md) · [Benchmark data](examples/synthetic/copper-benchmark.csv) · [Geological review checklist](docs/trust-checklist.md)

## Follow one drill interval

For sample **SYN_0012**, the primary lab file reports a value above its measuring range. A second assay measures the grade directly.

| Evidence | Reported copper | How the pipeline uses it |
|---|---:|---|
| [Four-acid assay](examples/synthetic/JOB1_four_acid.csv) | >10,000 ppm | Keeps the qualifier and original unit |
| [Ore-grade assay](examples/synthetic/JOB3_ore_grade.csv) | 1.532% | Selects 15,320 ppm because it satisfies the lower bound |
| [Synthetic reference](examples/synthetic/truth.csv) | 15,490.93 ppm | Scores the result after selection |

## How much information does capping lose?

I tested four lab files against **240 synthetic drill intervals across 12 holes**. Of the 28 intervals with a known copper grade above 1%, 27 have an ore-grade follow-up. The remaining interval uses the primary measurement. The reference grades are withheld from the selection rules.

![Copper grades for 28 synthetic intervals. The resolved assays track the known values. Capping at 1% obscures grades approaching 6%.](docs/copper-grades.svg)

| Treatment of those 28 intervals | Median absolute percentage error | Mean copper grade |
|---|---:|---:|
| Cap results at 10,000 ppm | 46.5% | 1.00% |
| Resolve by analytical method and range | 0.8% | 2.19% |
| Known synthetic grades | — | 2.19% |

Read the 0.8% with care. The synthetic ore-grade assays were generated with about 1% measurement noise, so that figure mostly reflects the assumption built into the data. The benchmark shows that the selection rules pick the right assay; it does not measure how accurate a real laboratory is. The 46.5% for capping is the more general point: a lower bound recorded as a value loses about half the grade in this setting.

The improvement depends on having a suitable second measurement. An unresolved over-range result remains a lower bound.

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

The [benchmark check](examples/verify_demo.py) parses 1,127 assay records, runs 20 control checks and compares the chosen grades with the saved benchmark. It needs only NumPy, pandas and Pydantic 2, so it also runs before the full install with `PYTHONPATH=src python examples/verify_demo.py`.

**One failed control is intentional.** The synthetic blank `JOB2_BLK` contains 240 ppm copper against a 10 ppm limit. The QA/QC command exits with code 2. The demo expects this and continues with a warning so you can inspect the affected data. Use `--failed-qaqc exclude` on export to remove results for a failed batch, method and element.

## Inspect the output

The full demo rebuilds its own database in `output/`. Keep your own project database outside that directory.

| Output | What to inspect |
|---|---|
| `demo.duckdb` | Raw assays, units, method priorities, samples and quality controls |
| `features.parquet` | One row per interval, coordinates, grades, qualifiers and validation groups |
| `features.decisions.csv` | Which method and batch supplied each value, and why |
| `features.audit.json` | Coverage, missing controls, failures and warnings |
| `features_clr.parquet` | Centred log-ratio features for complete rows in the selected element set |

The code separates [parsing](src/open_geochem_ml/generic_csv.py), [quality control](src/open_geochem_ml/checks.py), [duplicate precision](src/open_geochem_ml/precision.py), [method selection](src/open_geochem_ml/resolve.py), [storage and export](src/open_geochem_ml/duckdb_store.py) and [compositional transforms](src/open_geochem_ml/compositional.py).

## Quality control

Standards pass within 3 certified standard deviations, and a result beyond 2 SD is flagged so drift shows before it fails. Duplicates are judged against a relative limit plus an allowance of two detection limits, so pairs near detection are not failed on noise while high-grade pairs keep the full relative limit. `geochem-ml precision` reports how precision changes with grade: the half absolute relative difference (HARD) in grade bins, and a Thompson–Howarth fit of `sd = s0 + k × grade`. The [guide](docs/USAGE.md#qaqc-rules) lists the defaults, which need review for each project.

## Before modelling a prospect

Split drilling data by hole using `cv_group`. Random interval splits can put adjacent measurements from the same hole into both training and validation. Drill intervals currently share collar coordinates, so deviated holes require downhole survey corrections before 3D interpretation.

The copper benchmark uses synthetic data. The Luswishi example uses [published tables](examples/luswishi/README.md). The [public data notes](docs/public-data.md) outline ways to test other datasets. The method rankings and control limits need geological review for each project.

## Project layout

| Folder | Contents |
|---|---|
| `src/open_geochem_ml/` | The package and the `geochem-ml` command |
| `tests/` | Unit and end-to-end tests |
| `examples/` | Synthetic benchmark, Luswishi case study, demo scripts and a table inspector |
| `docs/` | Usage guide, review checklist, public data notes and the Luswishi results |

The [workflow](.github/workflows/ci.yml) lints, runs the benchmark check, the tests and the full demo on every push.

**Chiyangi Katanga** · Zambia · [MIT licence for code](LICENSE)
