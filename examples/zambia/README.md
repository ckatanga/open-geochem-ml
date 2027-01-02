# Zambian source data

Two workbooks, unmodified, both licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

| File | Source |
|---|---|
| `Babek et al.-JGE-Kafue-DATA.xlsx` | Ettler and Bábek (2025), dataset for "Trends of Cu and Co contaminated sediment dispersal along the Kafue River, the Zambian Copperbelt". [Zenodo 17079389](https://zenodo.org/records/17079389) |
| `Ettler-SCIAF-Zambia-DATASET.xlsx` | Ettler and others (2025), dataset for "Resource potential of slags from Zambian copper smelters". [Zenodo 17121959](https://zenodo.org/records/17121959) |

The runner checks the SHA-256 of both files before reading. The [independent checklist](source/workbook-scope.json) lists the reviewed rectangles, spacer rows and expected counts. It excludes the ICP-MS Sum column U and the final XRF spacer row 408. The four tables contribute 3,050, 7,486, 864 and 864 cells, including blanks. The runner validates the record before generating features.

## Assumptions

- **Positions** in `sites.csv` were transcribed from the [open-access Kafue paper](https://publications.cuni.cz/handle/20.500.14178/3309), which gives degrees and decimal minutes. Check them before mapping. Slag samples have no published position.
- **Core names.** `MUF 3` and `MUF3` are one core. `LU` in the leach table is taken as `LU5`, the only Luanshya core in the other tables.
- **Depths** are the top of a 5 cm interval. The laboratory table has Mufulira at 76 cm where the XRF has 75 cm. It may be a typing error, so the two are not joined.
- **Methods** are assigned by column group. The paper describes lithium borate fusion. Nickel appears twice with different limits. The second group has its own code and its digestion is `not_stated` pending confirmation.
- **Slag instrument** is `not_stated`. The source table provides no instrument name.

## Not loaded

- The XRF `cal` columns are derived from the raw readings. The summary quotes `AK127` for comparison only.
- Colour spectra, mineral spot analyses, mineral lists, grain sizes and magnetic susceptibility. None is a bulk assay.
- The `Sum` column and the limit for loss on ignition, printed as -5.1.
