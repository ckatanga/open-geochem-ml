# When is sample 14 the same sample?

Three ALS jobs in a published Zambian dataset report copper by the same method, ME-4ACD81.

| Job | CSV cell | Printed label | Copper (ppm) |
|---|---|---|---:|
| SD20123810 | BA24 | 14 | 749 |
| SD21171896 | BL24 | 14 | 1 |
| SD22015895 | BJ24 | 14 | 1 |

In a [test of the earlier reader](https://github.com/ckatanga/open-geochem-ml/tree/25d752253b27a855916ecc8aa54d35ce7ef582fe), we reformatted the copper columns and supplied the printed labels as sample IDs. The software treated those readings as repeats and calculated 250.33 ppm. The source checks passed against the reformatted files. That figure came from our test. The lab reported the three individual readings above.

The original files establish where each reading came from. The dispatch register or equivalent records must establish whether the submissions represent the same material. A matching label, method or grade cannot settle that question.

## Import a certificate

Keep the original CSV unchanged. Run these commands from an installation of Open Geochem ML. Here the original file is in the lab directory.

```bash
geochem-ml ingest --db pilot.duckdb --als --assays lab/SD20123810.csv
geochem-ml record evidence --db pilot.duckdb
geochem-ml validate evidence --sources lab
geochem-ml ingest --als --assays lab/SD20123810.csv --write-links review.csv
```

The first import retains every analytical cell. An unlinked row has a provisional key such as `ALS:SD20123810:results:24:14`. Each cell has a stable result ID with an additional column address. No provisional row can enter a model export. The unrestricted evidence record includes unlinked rows even if there are zero decisions. A project filter only includes samples registered to that project.

The last command creates a blank template and leaves the database alone. It refuses to overwrite an existing review.

## Review the identities

Use one review CSV per source. Treat all labels as text, including leading zeros. Keep the first five columns unchanged. They identify the batch, file kind, SHA-256 of the original, line number and printed label. Complete all three remaining fields for each verified row or leave all three empty.

| Field | What the reviewer supplies |
|---|---|
| `sample_id` | An ID from the project register, unique across the database |
| `relation` | `primary` for the first submission, `reassay` for a documented repeat of that sample, or `control` for a registered QC sample |
| `reference` | A retrievable record such as a dispatch number and line or a signed re-assay instruction |

Load the registered sample metadata and re-import the original with the reviewed template.

```bash
geochem-ml ingest --db pilot.duckdb --samples samples.csv
geochem-ml ingest --db pilot.duckdb --als --assays lab/SD20123810.csv --als-links review.csv
geochem-ml record reviewed-evidence --db pilot.duckdb
geochem-ml validate reviewed-evidence --sources lab
```

Load a primary before its re-assays. A field or pulp duplicate has a distinct registered ID and a parent. A QC file accepts only control links. The importer rejects conflicting assignments, stale files and second primaries for the same ID. The database stores the reviewed association separately. A later import without the review leaves existing links intact. To correct a confirmed mapping, retain the old record and rebuild in a fresh database with a corrected review.

A reviewer remains responsible for checking the reference, sample support, method comparability and QA/QC. The software checks the link structure. It cannot authenticate the dispatch document. The existing selection policy may combine documented same-method repeats. A re-assay link does not instruct it to supersede a result. See the [specification](../SPEC.md).

## Reproduce the Zambia check

Use Rafael Bacha's [Borealis V1 dataset](https://doi.org/10.5683/SP3/ABAXT8), *Replication Data for Petrology, age, and alteration of gabbroic rocks of the Katangan large igneous province, Central African Copperbelt, Zambia* (2024, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)). Download the [original ZIP](https://borealisdata.ca/api/access/dataset/:persistentId/?persistentId=doi:10.5683/SP3/ABAXT8&format=original). Run from this repository.

```bash
python -m pip install -e ".[dev]"
python examples/verify_als.py /path/to/archive.zip
```

The [check](../examples/verify_als.py) reads five files in Appendix 1, verifies their hashes and independently walks the known rows and columns. It compares every analytical cell to the saved record, checks label 14 and runs all five conformance checks. It makes no field assignments.

| Input | Source rows | Analytical cells | What the check found |
|---|---:|---:|---|
| Four results files | 127 | 5,893 | 40 labels recur across jobs. Three jobs report 89 copper readings. The fourth has no Cu column |
| One QC file | 52 | 3,640 | 659 reported numbers or limits, 2,979 empty cells and two LOI entries of `-0.01` retained for review |

Across both groups, 889 entries carry a `<` qualifier and three carry `>`. All five conformance checks pass with zero model decisions. This measures preservation and reproducibility. It establishes neither the number of distinct rocks nor the accuracy of the assays. No original certificates or register details are distributed with the code.

## Limits

- This reader covers the tested three-line ALS method, SAMPLE and DESCRIPTION header in final and QC CSVs. It reads UTF-8 and Windows-1252. A removed administrative preamble requires a confirmed `--batch-id`. Keep the `QC.csv` suffix for stripped QC files.
- The reader excludes `Pass2mm`, `Pass75um` and `Total`. Unsupported analytical columns, missing methods and inconsistent row widths stop the import. Unreadable measurements are kept as text. Digestion and instrument remain unspecified unless separately documented.
- A flat CSV still requires globally unique field IDs. If the same ID, analyte and method recur across active jobs involving a flat CSV, the default workflow holds the entire ID for review. Correct the input IDs against the register. The guard cannot infer identity across unrelated methods, within a single job or from undeclared historical sample numbering conventions.
- Historical spreadsheet layouts and programmatically supplied field IDs rely on the identities declared by the user. Test another laboratory or format separately before extending coverage.
