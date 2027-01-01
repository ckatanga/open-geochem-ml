# Zambian source data

Two workbooks, unmodified, both licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

| File | Source |
|---|---|
| `Babek et al.-JGE-Kafue-DATA.xlsx` | Ettler and Bábek (2025), dataset for "Trends of Cu and Co contaminated sediment dispersal along the Kafue River, the Zambian Copperbelt". [Zenodo 17079389](https://zenodo.org/records/17079389) |
| `Ettler-SCIAF-Zambia-DATASET.xlsx` | Ettler and others (2025), dataset for "Resource potential of slags from Zambian copper smelters". [Zenodo 17121959](https://zenodo.org/records/17121959) |

The runner checks both against their SHA-256 before reading. They are research data, not mine assays.

## Assumptions

- **Positions** in `sites.csv` were transcribed from the [open-access Kafue paper](https://publications.cuni.cz/handle/20.500.14178/3309), which gives degrees and decimal minutes. Check them before mapping. Slag samples have no published position.
- **Core names.** `MUF 3` and `MUF3` are one core. `LU` in the leach table is taken as `LU5`, the only Luanshya core in the other tables.
- **Depths** are the top of a 5 cm interval. The laboratory table has Mufulira at 76 cm where the XRF has 75 cm. It may be a typing error, so the two are not joined.
- **Methods.** The paper states lithium borate fusion for the laboratory table. Nickel appears twice with limits of 20 and 0.1 ppm, which means two methods, so the second group is loaded with its digestion marked `not_stated`.
- **Instrument for the slags** is entered as ICP-MS for want of a statement in the file.

## Not loaded

- The XRF `cal` columns. Each is a straight line through the raw reading, so it is a decision and not a measurement.
- Colour spectra, mineral spot analyses, mineral lists, grain sizes and magnetic susceptibility. None is a bulk assay.
- The `Sum` column and the limit for loss on ignition, printed as -5.1.
