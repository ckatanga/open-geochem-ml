# Changelog

## Unreleased

- Import multi-row ALS final and QC CSVs with separate, reviewable sample links. Keep unlinked rows in the evidence record and out of model exports.
- Withhold ambiguous flat CSV IDs when the same analyte and method recur across jobs. Add a reproducible check against five published files from Zambia.
- Verify Excel cell coverage against independent, hash-pinned ranges, including blanks and missing sheets.
- Carry analytical methods, batches and result IDs into GeoParquet. Require a single target method for the baseline model when the field is present.
- Separate Kafue copper selections by method, classify river sediment explicitly and leave the unspecified slag instrument unknown.
- Remove the inferred Mufulira laboratory grade and qualify the cobalt interpretation.

## 0.7.0

Tested on [Zambian data](docs/zambia-results.md), with a [draft Zambia profile](docs/zambia-profile.md).

- Excel workbooks, through a declared layout that states units, limits, methods and the meaning of each code. `--layout`.
- Screens flag unexplained blanks, values under their own limit and cobalt associated with elevated tungsten for review.
- A portable XRF can no longer overrule a laboratory result. Its noise was discarding good `<` results.
- Leach steps are separate quantities, such as `Cu_F1`.
- `process` samples (slag, tailings, concentrate) need no coordinates. A method may leave `is_near_total` empty.
- Record format 0.2 adds `lower_limit_ppm`, `code_meaning` and the `flags` table. The default policy is now 1.1.

## 0.6.0

The project is now an open evidence record for lab results first, and a toolkit second. See [PRINCIPLES.md](PRINCIPLES.md) and [SPEC.md](SPEC.md).

Breaking changes:

- Modules moved into `core`, `policies` and `apps`, for example `open_geochem_ml.policies.resolve`. Core may not import the other two.
- Stored lab results can no longer be replaced. Different results under a stored batch ID are refused; use `--supersedes` with a new batch ID. `GeochemStore.upsert_assays` is now `add_assays`.

Additions:

- Every result records its source file, hash, line and column. Blank cells, lab codes and unreadable text are kept instead of only counted.
- `geochem-ml record` and `geochem-ml validate`: a portable record and five levels of checks, including a replay of every decision.
- Policies: all QA/QC and selection rules in one versioned, replaceable file. `--policy` and `geochem-ml policy`.
- Every lab result ends in one named state.
- No verdict depends on the order in which files were loaded.
- Eight hand-written test certificates that other programs can use, and a JSON Schema for a result.

Default values and exported grades are unchanged from 0.5.0. Databases from 0.3 to 0.5 still open, but their results have no source cell recorded.

## 0.5.0

Brings together three branches: the Luswishi Dome study, the 0.4.0 fixes and the 0.3.1 hardening rules. Where the two sets of QA/QC rules differed:

- Failed batches are left out by default (from 0.3.1), and their ore-grade follow-ups are withheld (from 0.4.0). `require-pass` withholds follow-ups in the same way.
- Pulp duplicates fail a batch as a set (from 0.4.0). Field duplicates never do (from 0.3.1).
- Repeats that straddle the upper limit stay a lower bound (from 0.4.0). Repeats more than 10% beyond a bound are conflicts and are left out (from 0.3.1).
- A measured repeat above an older, lower upper limit is now used.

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

## 0.3.1

- Bounds-aware blank checks: indeterminate limits no longer pass by default; censored duplicates are not judged. A `<` blank passes only against a loaded blank limit. Detection limits come from the same batch, method and element, falling back to other batches of that method.
- Incompatible assay bounds and repeat conflicts are flagged and excluded from features by default, with decision evidence retained. Values within 10% of a bound are treated as analytical noise, and a `<` from a partial digest no longer contradicts a near-total result.
- Prevent cross-project metadata overwrite by rejecting sample ID collisions; IDs must be globally unique.
- Exclude assays with a failed standard or blank by default. Failed duplicates are reported and only excluded by `require-pass`. Warn when exclusions move the mean or median grade by more than 10%; report missing/inconclusive coverage per batch, method and element. Add require-pass mode and an explicitly diagnostic benchmark export.

## 0.3.0

- Package layout: code in `src/open_geochem_ml`, tests in `tests/`, the synthetic example in `examples/`, guides in `docs/`. Module names drop the `geochem_` prefix, so imports are now `from open_geochem_ml.policies.resolve import resolve`.
- GitHub Actions runs lint, the benchmark check, the tests and the demo on Python 3.10, 3.12 and 3.13.
- QA/QC: CRM results beyond 2 SD pass with a warning. Duplicates allow two detection limits on top of the relative limit when a detection limit is known.
- New `geochem-ml precision` command: HARD by grade bin and a Thompson–Howarth fit.
- New `examples/inspect_lab_table.py` for tables copied from papers and data repositories, and a real-data test plan for the Luswishi Dome dataset.
- The README explains what the synthetic benchmark does and does not show.

## 0.2.0

- First public version: parsing, method resolution, QA/QC, DuckDB storage, GeoParquet export and CLR transforms.
