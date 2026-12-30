# Open Geochem ML

**What should an exploration model learn from a copper assay reported as `>10000 ppm`?**

The laboratory has established a lower bound of 1% copper. Recording that result as exactly 1% makes very different intervals look identical. I built a Python pipeline that preserves the original reading, checks lab controls and selects a compatible follow-up assay when one exists.

The result is a traceable dataset for exploration analysis. The pipeline stops at feature preparation. It does not predict a discovery or estimate drilling savings.

[Run the example](#run-the-example) · [Input and export guide](USAGE.md) · [Benchmark data](copper-benchmark.csv) · [Geological review checklist](trust-checklist.md)

## Follow one drill interval

For sample **SYN_0012**, the primary lab file reports a value above its measuring range. A second assay measures the grade directly.

| Evidence | Reported copper | How the pipeline uses it |
|---|---:|---|
| [Four-acid assay](JOB1_four_acid.csv) | >10,000 ppm | Keeps the qualifier and original unit |
| [Ore-grade assay](JOB3_ore_grade.csv) | 1.532% | Selects 15,320 ppm because it satisfies the lower bound |
| [Synthetic reference](truth.csv) | 15,490.93 ppm | Scores the result after selection |

## How much information does capping lose?

I tested four lab files against **240 synthetic drill intervals across 12 holes**. Of the 28 intervals with a known copper grade above 1%, 27 have an ore-grade follow-up. The remaining interval uses the primary measurement. The reference grades are withheld from the selection rules.

![Copper grades for 28 synthetic intervals. The resolved assays track the known values. Capping at 1% obscures grades approaching 6%.](copper-grades.svg)

| Treatment of those 28 intervals | Median absolute percentage error | Mean copper grade |
|---|---:|---:|
| Cap results at 10,000 ppm | 46.5% | 1.00% |
| Resolve by analytical method and range | 0.8% | 2.19% |
| Known synthetic grades | — | 2.19% |

The improvement depends on having a suitable second measurement. An unresolved over-range result remains a lower bound. Testing on a real deposit remains an open step.

## Run the example

Use Python 3.12 in a clean virtual environment. On Windows, create it with `py -3.12 -m venv .venv` and activate it with `.\.venv\Scripts\Activate.ps1`. On macOS or Linux, use `python3.12 -m venv .venv` and `source .venv/bin/activate`.

```bash
python -m pip install -e ".[dev]"
python verify_demo.py
python run_demo.py
geochem-ml trace SYN_0012 --element Cu --db output/demo.duckdb
python -m pytest -q
```

The [benchmark check](verify_demo.py) parses 1,127 assay records, runs 20 control checks and compares the chosen grades with the saved benchmark. It can also run with only NumPy, pandas and Pydantic 2 installed.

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

The code separates [parsing](geochem_generic_csv.py), [quality control](geochem_checks.py), [method selection](geochem_resolve.py), [storage and export](geochem_duckdb_store.py) and [compositional transforms](geochem_compositional.py).

## Before modelling a prospect

Split drilling data by hole using `cv_group`. Random interval splits can put adjacent measurements from the same hole into both training and validation. Drill intervals currently share collar coordinates, so deviated holes require downhole survey corrections before 3D interpretation.

All bundled readings, locations and identifiers are synthetic. The [public data notes](public-data.md) outline ways to test other datasets. The method rankings and control limits need geological review for each project.

**Chiyangi Katanga** · Zambia · [MIT licence](LICENSE)

## Automated checks

Run the tests above locally. The [GitHub Actions workflow](ci.yml) is a template in this single-directory edition. To enable it, move the file to `.github/workflows/ci.yml` on GitHub and commit the change.
