# Luswishi Dome, Zambia

A reported **50 ppm CuO** and **less than 50 ppm CuO** are different observations. In the published workbook, sample D490 is exactly at the reporting limit. D438, D440 and D482 fall below it. The import preserves the distinction all the way from Excel to GeoParquet.

[Explore the 19 collars](../examples/luswishi/collars.geojson) · [Inspect the six CuO results](../examples/luswishi/cuo.csv) · [Review log matches](../examples/luswishi/log_review.csv) · [Read the audit](../examples/luswishi/summary.json)

## Reproduce the import

Run from the repository root in a Python 3.10+ virtual environment.

```bash
python -m pip install -e ".[dev]"
python examples/run_luswishi.py
geochem-ml trace D438 --element CuO --db output/luswishi/luswishi.duckdb
python -m pytest -q tests/test_luswishi.py
```

After installation, this example runs offline. The [runner](../examples/run_luswishi.py) checks the five [original tables](../examples/luswishi/source/) against a SHA-256 manifest. Use `--source PATH` to check a fresh extraction of Mendeley v1, or `--out PATH` to select a different output directory. Re-running rebuilds the example database. Keep personal work outside that directory.

## Trace a reading to its source

The [study](https://doi.org/10.1016/j.jafrearsci.2021.104349) gives one depth for each sample in Table 1. The whole-rock spreadsheet records mass percentages in the **Raw data** sheet of report A19-15556. Multiply the percentage by 10,000 for ppm of the same chemical species and keep the comparison sign.

| Sample | Drill hole | Measured depth (m) | Cell | Reported CuO (wt%) | CuO (ppm) |
|---|---|---:|---|---:|---:|
| D438 | CZCD0011 | 234.4 | F9 | < 0.005 | < 50 |
| D440 | CZCD0011 | 250.6 | F12 | < 0.005 | < 50 |
| D452 | CZCD0005 | 829.4 | F11 | 0.024 | 240 |
| D472 | CL87 | 92.0 | F7 | 0.009 | 90 |
| D482 | CL87 | 450.0 | F10 | < 0.005 | < 50 |
| D490 | LCP-MUJI-DH0003 | 171.1 | F8 | 0.005 | 50 |

Read `CuO_ppm` with `CuO_ppm_qual`. The numeric field for a censored result holds the bound. The database retains the stated lower detection limits for exact results too. CuO is copper oxide. The data provide no elemental Cu grades.

## What the import retains

| Published observations | Treatment |
|---|---|
| 6 rock samples, 4 holes | Each sample has a point depth and the collar coordinates. The importer leaves interval endpoints empty. |
| 126 result cells in the raw sheet | 102 determinations across 17 fields enter the assay pipeline. All 126 cells remain traceable in `source_results`. |
| 90 fusion XRF, 6 titration, 6 gravimetric determinations | The original method row supplies the codes. Total iron as Fe₂O₃ (`Fe2O3T`), FeO and loss on ignition (`LOI`) remain distinct. |
| 11 below detection | The qualifier and limit survive. None of these results exceeds the upper range. |
| 3,158 mineral chemistry values | A separate table holds 1,974 garnet profile readings and 1,184 other mineral readings. Source sheet and cell identify each observation. |
| 270 log intervals | All rows survive, including intervals with missing core. Each row retains the Excel row number and the original log ID. |

The importer omits totals, the second LOI field and recalculated iron from the feature matrix. It reads only the lithology labels from the **Recalculated** sheet. For electron probe microanalysis (EPMA), it excludes totals, the formula-based average, oxygen references and calculated cations. The 192 amphibole readings have no explicit unit on that sheet, so the unit stays blank. Sample D485 occurs only in the mineral workbook.

## Where the evidence runs out

- **Location.** The source says UTM WGS84. The example infers [zone 35S](https://epsg.io/32735) from the study area and keeps the original eastings and northings for review. All geometries refer to the surface collar. Downhole survey data would be needed for 3D positions.
- **Hole identity.** Ten log IDs match as written. Removing spaces in three collar IDs and harmonising zero padding for four ZNADD IDs resolves another seven. The IDs `CZC00D11` and `MP40` remain unresolved. Their 25 rows have null hole IDs. The paper independently places two samples in CZCD0011, so their location does not depend on guessing a log ID.
- **Continuity.** Two rows follow gaps and eight overlap earlier intervals. The logged end differs from collar depth for CL87, CL102 and LCP-MUJI-DH0003. The source depths are unchanged. The [data article](https://doi.org/10.1016/j.dib.2021.107525) explains that damaged trays forced some depth estimates.
- **Laboratory controls.** The study reports lab QA/QC. The released tables lack the control readings needed to recheck standards, blanks or duplicates. The audit warns that the batch is unverified.
- **Scope.** The authors selected rocks for metamorphic research. This case tests data handling. It cannot establish a prospect ranking, discovery probability, over-range assay performance or drilling savings.

## Inspect the outputs

The runner writes `output/luswishi/`. The six context tables are also available as CSV files.

| Output | Purpose |
|---|---|
| `luswishi.duckdb` | Normal project tables plus `collars`, `lithology`, `log_review`, `sample_locations`, `source_results` and `mineral_results` |
| `features.parquet` | Six locations referenced to collars, point depths, qualifiers and hole-based validation groups |
| `features.decisions.csv` and `features.audit.json` | How the project selected values and which controls it could check |
| `assays.csv` and `cuo.csv` | Wide lab input and a trace of the six copper oxide results |
| `collars.geojson` | All 19 surface locations with the number of whole-rock samples for each |
| `summary.json` and `SOURCES.md` | Review flags, provenance, file checksums and attribution |

To inspect one result in DuckDB, open `output/luswishi/luswishi.duckdb` and run

```sql
SELECT a.sample_id, s.hole_id, s.sample_depth_m, r.source_cell,
       a.raw_value, a.raw_unit, a.qualifier, a.numeric_value, a.unit
FROM assays_raw a
JOIN sample_locations s USING (sample_id)
JOIN source_results r ON a.assay_id = r.assay_id
WHERE a.element = 'CuO'
ORDER BY a.sample_id
```

## Credit

Kabang'u Grace Sakuwaha, Toru Takeshita and Ahmed Hussein Ahmed (2021), [Geology and metamorphic conditions of the Luswishi Dome, Copperbelt, Zambia](https://doi.org/10.17632/bdtfd4ksrr.1), Mendeley Data v1, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). [Source and transformation notes](../examples/luswishi/README.md).
