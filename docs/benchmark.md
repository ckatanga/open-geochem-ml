# The synthetic copper benchmark

An invented dataset with known true grades, used to check the selection rules. It says nothing about a real laboratory.

## Follow one drill interval

For sample **SYN_0012**, the primary lab file reports a value above its measuring range. A second assay measures the grade directly.

| Evidence | Reported copper | How the pipeline uses it |
|---|---:|---|
| [Four-acid assay](../examples/synthetic/JOB1_four_acid.csv) | >10,000 ppm | Keeps the qualifier and original unit |
| [Ore-grade assay](../examples/synthetic/JOB3_ore_grade.csv) | 1.532% | Selects 15,320 ppm because it satisfies the lower bound |
| [Synthetic reference](../examples/synthetic/truth.csv) | 15,490.93 ppm | Scores the result after selection |

## Results

The test uses four lab files and **240 synthetic drill intervals across 12 holes**. Of the 28 intervals with a known copper grade above 1%, 27 have an ore-grade follow-up. The remaining interval uses the primary measurement. The reference grades are withheld from the selection rules.

![Copper grades for 28 synthetic intervals. The resolved assays track the known values. Capping at 1% obscures grades approaching 6%.](copper-grades.svg)

| Treatment of those 28 intervals | Median absolute percentage error | Mean copper grade |
|---|---:|---:|
| Cap results at 10,000 ppm | 46.5% | 1.00% |
| Resolve by analytical method and range | 0.8% | 2.19% |
| Known synthetic grades | — | 2.19% |

Read the 0.8% with care. The synthetic ore-grade assays were generated with about 1% measurement noise, so that figure mostly reflects the assumption built into the data. The benchmark shows that the selection rules pick the right assay; it does not measure how accurate a real laboratory is. The 46.5% for capping depends on how rich the synthetic ore is. On real Babbitt grades the same mistake costs 18%.

The improvement depends on having a suitable second measurement. An unresolved over-range result remains a lower bound. No public dataset with over-range copper, follow-up assays and lab controls has been found yet, so method selection is proven only on synthetic data.

The [benchmark check](../examples/verify_demo.py) parses 1,136 assay records, runs 28 control checks and compares the chosen grades with the saved benchmark. It needs only NumPy, pandas and Pydantic 2, so it also runs before the full install with `PYTHONPATH=src python examples/verify_demo.py`.

**One failed control is intentional.** The synthetic blank `JOB2_BLK` contains 240 ppm copper against a 10 ppm limit. The QA/QC command exits with code 2. The demo expects this. The default export leaves out the failed batch, so copper covers 120 of 240 intervals. Follow-up assays for the same samples are withheld too: they cover only the richest intervals, and keeping them alone would raise the mean grade of those holes sevenfold. A separate diagnostic file keeps the failed assays with `--failed-qaqc warn`, only to reproduce the benchmark above. `--failed-qaqc require-pass` also leaves out batches without a passing control.
