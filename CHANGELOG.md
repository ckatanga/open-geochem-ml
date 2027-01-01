# Changelog

## 0.4.0

Fixes that change exported values:

- `--failed-qaqc exclude` no longer leaves only the ore-grade follow-ups of a failed batch. In the demo this had raised mean copper in those holes from 0.33% to 2.42%.
- A re-assay replaces a result from a failed batch. They used to be averaged.
- Repeats that straddle the upper limit stay a lower bound, so an ore-grade method can take over. The over-range repeat used to be discarded.
- Duplicates fail a batch only as a set (10 or more pairs, under 90% passing). One poor pair used to fail it.
- A sample ID can no longer be overwritten by another project.

Additions:

- `geochem-ml model`: a baseline scored on unseen holes and blocks, against inverse distance.
- Downhole surveys by minimum curvature, and `mid_elev_m` for drill intervals.
- Total and acid-soluble copper and cobalt, with their ratio.
- A QA/QC status beside every exported value.
- Real-data runs on Babbitt drillholes and Kola quality-control data.
- Controls for the synthetic ore-grade and aqua regia batches.

`geochem-ml qaqc` now exits with code 2 when a batch fails, not when any single check fails.

## 0.3.0

- Package layout: code in `src/open_geochem_ml`, tests in `tests/`, the synthetic example in `examples/`, guides in `docs/`. Module names drop the `geochem_` prefix, so imports are now `from open_geochem_ml.resolve import resolve`.
- GitHub Actions runs lint, the benchmark check, the tests and the demo on Python 3.10, 3.12 and 3.13.
- QA/QC: CRM results beyond 2 SD pass with a warning. Duplicates allow two detection limits on top of the relative limit when a detection limit is known.
- New `geochem-ml precision` command: HARD by grade bin and a Thompson–Howarth fit.
- New `examples/inspect_lab_table.py` for tables copied from papers and data repositories, and a real-data test plan for the Luswishi Dome dataset.
- The README explains what the synthetic benchmark does and does not show.

## 0.2.0

- First public version: parsing, method resolution, QA/QC, DuckDB storage, GeoParquet export and CLR transforms.
