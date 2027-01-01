# Related standards

This project fills one gap and should not rebuild what exists. Reviewed in January 2027.

| Existing work | What it does well | Position here |
|---|---|---|
| [ISO 19156 / OGC Observations, Measurements and Samples](https://docs.ogc.org/as/20-082r4/20-082r4.html) | The concepts: sample, procedure, observation, result | Use its concepts |
| [GeoSciML 4.1](http://schemas.opengis.net/gsml/4.1/) laboratory analysis | Terms for sessions, processes and instruments | Map to its terms. Do not use its XML |
| [IGSN](https://www.geosamples.org/services/igsn-ids) | Persistent sample identifiers | Optional field, planned |
| [Australian digital reporting guideline 5.0](https://www.australiaminerals.gov.au/__data/assets/pdf_file/0005/189392/Australian-guidelines-for-the-submission-of-digital-exploration-data-V5.0-Mar-2026.pdf) and [Western Australia's version](https://www.wa.gov.au/system/files/2025-10/mineral-exploration-tenements-guideline.pdf) | Drilling, assay and QA/QC files. Not applicable in Zambia | A model to learn from, and a later adapter |
| [Open Mining Format](https://gmggroup.org/omf/) | 3D surfaces and block models | Export target for later. Not for lab results |
| [OneGeochemistry](https://zenodo.org/records/14222982) | Coordination across research geochemistry | Seek review |

## The gap

None of those reviewed carries all five of these together:

1. The reported text beside the number, with `<` and `>` kept per value
2. Total and partial results that cannot be merged by accident
3. Corrected, repeated and superseded results side by side
4. The QA/QC verdict beside each value, with the rules that produced it
5. The reason one value was preferred over another

## Approximate mapping

| This record | Observations, Measurements and Samples | Western Australia header |
|---|---|---|
| `sample_id` | MaterialSample | Sample ID column |
| `batch_id` | | H0702 |
| `lab_name` | | H0801 |
| `analyte` | observedProperty | H1000 |
| `method_code` | Procedure | H0800, H1002 |
| `raw_unit` | Result unit | H1001 |
| `value_ppm` | Result | Data column |
| `decisions` | | H1006, the preferred flag without its reason |
| `raw_value`, `qualifier`, `states` | No direct equivalent found | No direct equivalent found |

This mapping comes from reading the documents. It has not been tested with an adapter or reviewed by either body. SGS, Intertek and Bureau Veritas formats, commercial geology databases and Zambian submission rules were not examined.
