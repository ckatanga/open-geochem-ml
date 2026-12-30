# Changelog

## 0.3.0

- Package layout: code in `src/open_geochem_ml`, tests in `tests/`, the synthetic example in `examples/`, guides in `docs/`. Module names drop the `geochem_` prefix, so imports are now `from open_geochem_ml.resolve import resolve`.
- GitHub Actions runs lint, the benchmark check, the tests and the demo on Python 3.10, 3.12 and 3.13.
- QA/QC: CRM results beyond 2 SD pass with a warning. Duplicates allow two detection limits on top of the relative limit when a detection limit is known.
- New `geochem-ml precision` command: HARD by grade bin and a Thompson–Howarth fit.
- New `examples/inspect_lab_table.py` for tables copied from papers and data repositories, and a real-data test plan for the Luswishi Dome dataset.
- The README explains what the synthetic benchmark does and does not show.

## 0.2.0

- First public version: parsing, method resolution, QA/QC, DuckDB storage, GeoParquet export and CLR transforms.
