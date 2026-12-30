# Real-data test: Luswishi Dome

**Status: planned, not yet run.** This page records what has been checked so far and how to finish the test. Results will replace this section once the files have been loaded.

## The dataset

Sakuwaha, K. G., Takeshita, T. and Ahmed, A. H. (2021). *Geology and metamorphic conditions of the Luswishi Dome, Copperbelt, Zambia.* Mendeley Data, V1. [doi:10.17632/bdtfd4ksrr.1](https://doi.org/10.17632/bdtfd4ksrr.1). Licence CC BY 4.0, confirmed on the dataset page in December 2026.

| File | Size | What it holds |
|---|---:|---|
| Whole rock geochemical data.xlsx | 16.3 KB | Whole-rock compositions of selected samples, by fusion XRF |
| Drill logs.xlsx | 21.2 KB | Summary lithology descriptions for the logged holes |
| Drill hole coordinates.docx | 17.6 KB | Collar locations |
| Major minerals_all.xlsx, Garnet line profiles.xlsx | 245 KB | Microprobe mineral chemistry, not assays |
| Pseudosections | | Perple_X modelling output, not assays |

The whole-rock file's published SHA-256 is `154f0500edd54b6ba72ea441aa7720583fe1726992e98bf585b97ef5fc8d6d3f`. Check it after downloading.

## What to expect before running it

These are expectations from the dataset description, to be confirmed or corrected by the run.

- **It tests parsing, not the copper benchmark.** The study is a metamorphic petrology study of selected samples. Fusion XRF reports major oxides in wt%. Copper may be missing or reported only at trace level, so over-range copper is unlikely and the method-resolution logic will probably not be exercised.
- **There is no QA/QC.** The page does not mention standards, blanks or duplicates. `geochem-ml qaqc` should report no results, and the export audit should list every batch as having no usable QA/QC. That warning is the correct answer.
- **Coordinates may need converting.** Zambian collars are often in UTM zone 35S. The loader expects WGS84 latitude and longitude, so convert first and record how.
- **Samples may be points, not intervals.** If the logs give one depth per sample, use a short interval around it and say so in the audit notes.
- **Published tables use their own codes.** Values such as `bdl` or `n.d.` are refused by the parser on purpose, because they carry no detection limit. Replace them with `<limit` only where the paper states the limit.

## Steps

```bash
python -m pip install -e ".[dev]" openpyxl
python examples/inspect_lab_table.py "Whole rock geochemical data.xlsx" --out real-data/ --method XRF-FUS
```

The inspector transposes sample-per-column tables, joins a separate unit row to the headers, drops summary rows and parses the result without a database. Its report lists the analytes found, censored values, columns without units and refused cells. Then:

1. Build `real-data/samples.csv` from the coordinates and logs: `sample_id`, `project_id` (`LUSWISHI`), `sample_type` (`drill_core`), latitude, longitude, `hole_id`, `from_m`, `to_m`, lithology.
2. Write `real-data/methods.csv` with one row for fusion XRF (`lithium_borate_fusion`, `XRF`, `is_near_total` true).
3. Load and export:

```bash
geochem-ml ingest --db real-data/luswishi.duckdb --samples real-data/samples.csv --methods real-data/methods.csv
geochem-ml ingest --db real-data/luswishi.duckdb --assays real-data/<sheet>.csv --batch-id LUSWISHI_XRF --method XRF-FUS
geochem-ml qaqc --db real-data/luswishi.duckdb
geochem-ml export real-data/luswishi.parquet --db real-data/luswishi.duckdb --project LUSWISHI
```

4. Publish the audit file and the inspector's report here, warnings included, with the citation above.

## What this test can and cannot show

It can show whether the parser and export handle a real published table without hand-editing, and that the audit reports missing QA/QC honestly. It cannot show whether resolving over-range copper improves a real exploration model. That needs a dataset with ore-grade follow-up assays and lab controls, such as a company drill database or the national survey data listed in [public data](public-data.md).
