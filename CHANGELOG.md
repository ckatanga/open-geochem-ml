# Changelog

## 0.3.1

- Bounds-aware blank checks: indeterminate limits no longer pass by default; censored duplicates are not judged. A `<` blank passes only against a loaded blank limit. Detection limits come from the same batch, method and element, falling back to other batches of that method.
- Incompatible assay bounds and repeat conflicts are flagged and excluded from features by default, with decision evidence retained. Values within 10% of a bound are treated as analytical noise, and a `<` from a partial digest no longer contradicts a near-total result.
- Prevent cross-project metadata overwrite by rejecting sample ID collisions; IDs must be globally unique.
- Exclude assays with a failed standard or blank by default. Failed duplicates are reported and only excluded by `require-pass`. Warn when exclusions move the mean or median grade by more than 10%; report missing/inconclusive coverage per batch, method and element. Add require-pass mode and an explicitly diagnostic benchmark export.

## 0.3.0

- Package layout: code in `src/open_geochem_ml`, tests in `tests/`, the synthetic example in `examples/`, guides in `docs/`. Module names drop the `geochem_` prefix, so imports are now `from open_geochem_ml.resolve import resolve`.
- GitHub Actions runs lint, the benchmark check, the tests and the demo on Python 3.10, 3.12 and 3.13.
- QA/QC: CRM results beyond 2 SD pass with a warning. Duplicates allow two detection limits on top of the relative limit when a detection limit is known.
- New `geochem-ml precision` command: HARD by grade bin and a Thompson–Howarth fit.
- New `examples/inspect_lab_table.py` for tables copied from papers and data repositories, and a real-data test plan for the Luswishi Dome dataset.
- The README explains what the synthetic benchmark does and does not show.

## 0.2.0

- First public version: parsing, method resolution, QA/QC, DuckDB storage, GeoParquet export and CLR transforms.
