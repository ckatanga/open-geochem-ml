# What a geologist should check

JORC Table 1 asks about assay quality, partial or total digestion, verification, data storage and adjustments to assays. This tool helps answer some of that. It does not make data JORC compliant. A Competent Person still has to judge it.

| Question | Where to look |
|---|---|
| Can I get back to the lab certificate? | `geochem-ml trace` shows the reported text, unit, batch and method |
| Why this number and not another? | `features.decisions.csv` |
| Did the standards, blanks and duplicates pass? | `geochem-ml qaqc`, and the `_qaqc` column beside every value |
| Is the digest partial or total? | `is_near_total` in the methods file. Mixing the two raises a warning |
| Were any assays adjusted? | Only averaged repeats and unit conversions. Both are recorded |
| What was left out? | Warnings and `features.audit.json` |

## Before relying on it

1. Reload a finished project and compare it with your existing database, sample by sample. Explain every difference.
2. Pick 50 values at random and check them against the signed certificates.
3. Include the awkward samples: ore-grade, below detection, re-assayed and failed batches.
4. Have a geologist set the method ranks and QA/QC limits, and sign off on them.
5. Run it beside the existing database until the differences stop.
