# What the Zambian workbooks show

```bash
python -m pip install -e ".[dev]"
python examples/run_zambia.py
geochem-ml validate output/zambia/record --sources examples/zambia/source
```

The two workbooks contain 12,264 cells in the [reviewed ranges](../examples/zambia/source/workbook-scope.json). They describe 392 river sediment intervals along the Kafue and 48 smelter slag samples. They cannot establish an ore grade or the economics of drilling. See the [sources and assumptions](../examples/zambia/README.md).

## One missing laboratory result at Mufulira

The laboratory table reports copper for 49 of 50 samples. At 40 cm, three cells in the source workbook tell us exactly what was published.

| Source for `KAFUE-MUF3-40` | Cell | Copper (ppm) |
|---|---|---:|
| Laboratory | `ICP-MS data!BC30` | Blank |
| Raw XRF | `Mag. Susc. and EDXRF data!Q127` | 18,817.12 |
| Authors’ calibration of that XRF reading | `Mag. Susc. and EDXRF data!AK127` | 12,443.76 |

The raw reading exceeds those for all 48 sample IDs with both lab and XRF copper. Across the full set of 394 raw readings, three are higher. The calibrated value comes from the same reading. It provides context only and is excluded from the evidence and feature tables.

The `possible_lost_over_range` flag prompts a check of the original certificate. The workbook gives no reason for the blank. The record keeps it as `not_reported` with no value or inferred bound.

## How to use the copper export

`output/zambia/kafue_copper.csv` separates the 49 selected lab values from the 343 selected raw XRF values. Each row links back to its method, batch and result IDs. These counts describe the chosen values. The evidence record also retains readings that the policy did not select.

The general GeoParquet export keeps `Cu_ppm` for compatibility. Filter by `Cu_ppm_method` before comparing grades. The baseline model requires one target method per run when that metadata is present. A difference between methods can otherwise look like a spatial pattern.

## Cobalt and tungsten need a preparation check

All 50 lab samples have tungsten above the policy threshold of 50 ppm. The median is 507.25 ppm. The screen therefore flags every sample with bulk cobalt and cannot distinguish individual cases. Only three samples have both bulk cobalt and four reported leach steps.

| Mufulira depth | Bulk Co (ppm) | Sum of leach steps (ppm) | W (ppm) |
|---|---:|---:|---:|
| 35 cm | 440.1 | 393.6 | 211.6 |
| 65 cm | 174.6 | 90.9 | 834.7 |
| 125 cm | 148.6 | 3.4 | 985.8 |

Leach recovery can differ from a bulk analysis. The grinding material is unspecified. These three comparisons cannot establish contamination or quantify how much cobalt came from preparation. Check preparation records, blanks and paired splits before attributing a cause. The screen leaves all values unchanged.

## What the checks cover

- The validator checks the workbook hashes, cell addresses and contents. Removing `Q127` fails L0 even if the rest of the record is regenerated. Replacing it with a duplicate also fails at the original row count.
- The 80 slag cells marked `nd` mean “not determined” in this workbook. The slag instrument is recorded as `not_stated`.
- The 22 negative leach values remain available for review and are excluded from modelling. The four leach steps remain distinct from totals.
- Two slag samples report 0.15 ppm silver while the batch also reports `<0.3`. This pattern warrants review. It does not show how those values were produced.

All five [conformance levels](../SPEC.md#conformance) pass with the original files. Neither workbook supplies the controls needed to demonstrate laboratory accuracy. A pass verifies preservation and reproducibility within the declared scope.
