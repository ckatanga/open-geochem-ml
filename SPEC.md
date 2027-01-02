# Assay evidence record 0.2

**Status: draft.** One implementation exists, and no laboratory, regulator or company has adopted it. Expect changes before 1.0.

This is a profile for passing laboratory results between programs without losing what the laboratory said. It is not a new standard for samples, maps or block models. [Related standards](docs/related-standards.md) explains what it builds on.

## The record

A record is a folder of Parquet files and a `manifest.json`.

| File | One row is | Layer |
|---|---|---|
| `results` | One lab cell | Fact |
| `samples` | One sample, including standards, blanks and duplicates | Fact |
| `als_rows` | One source row and its reviewed or provisional identity. Required for ALS imports | Reference |
| `batch_links` | A corrected batch and the batch it supersedes | Fact |
| `decisions` | The value chosen for a sample and analyte, with the reason, the policy and the results used | Decision |
| `states` | What became of one lab cell | Decision |
| `qc` | One check on a standard, blank or duplicate | Decision |
| `flags` | A sign that a result was lost or altered, for a person to check. Optional | Decision |
| `methods`, `crm_certificates`, `blank_limits` | What a policy needs in order to run again | Reference |

The manifest holds `spec`, `spec_version`, `licence`, `confidentiality`, the full `policy`, and the row count and SHA-256 of every file.

## A result

[`spec/result.schema.json`](spec/result.schema.json) is the exact definition.

| Field | Required | Meaning |
|---|---|---|
| `result_id` | Yes | Unique in the record |
| `sample_id`, `sample_role` | Yes | The sample, and whether it is routine, a control, or undescribed |
| `batch_id` | Yes | Lab job or certificate |
| `analyte`, `method_code` | Yes | What was measured, and how. Acid-soluble copper is `CuAS` |
| `raw_value`, `raw_unit` | Yes | The cell as delivered |
| `status` | Yes | `reported`, `not_reported` or `unreadable` |
| `qualifier`, `value_ppm` | When reported | `=`, `<` or `>`, and the number in ppm. With `<` or `>` the number is a limit |
| `repeat_no` | No | 1 for the first result, 2 and up for repeats |
| `lab_name`, `digestion`, `instrument`, `near_total` | Recommended | Needed to compare laboratories and to tell partial from total |
| `lower_limit_ppm` | Recommended | The lower detection limit the lab stated for this result |
| `code_meaning` | When declared | What the file says a code such as `nd` means. A code that contains a number cannot be declared |
| `source_file`, `source_sha256`, `source_row`, `source_column` | Recommended | The cell it came from. Required for L0 |

## Sample identity

The manifest records `identity_rule` as `submission-v1` for new exports. The [ALS reader](docs/als.md) preserves each printed label in `als_rows` alongside its source file, SHA-256, row, job, kind, sample key, relation and review reference. Each job, kind and row identifies one submission. Unlinked rows have a reserved `ALS:` key and unknown role. Only documented links to registered IDs make them eligible for selection or QA/QC. The evidence record can contain zero decisions. A project-specific record excludes unregistered rows.

L0 compares the analytical cells and row labels in each recorded ALS file with the original. L3 checks the link inventory, roles and primary relationships. L4 reapplies the selection policy using the recorded identities. These checks cannot prove the underlying physical identity.

## States

| State | Meaning |
|---|---|
| `used` | Part of a chosen value |
| `not_preferred` | A higher-ranked method was used |
| `conflict` | Contradicts another result |
| `batch_rejected` | The policy rejected its batch |
| `follow_up_withheld` | The batch that triggered this follow-up was rejected |
| `replaced_by_reassay` | A clean re-assay was used instead |
| `superseded` | A corrected certificate reports it again |
| `control` | A standard, blank or duplicate |
| `no_value` | A blank cell, a lab code or unreadable text |
| `no_sample_metadata` | No registered sample, including an unlinked ALS row |
| `identity_review` | The same sample ID, analyte and method recur across active batches involving a flat CSV. The sample is withheld pending review |

## Conformance

| Level | What it proves |
|---|---|
| L0 Preserve | Original file hashes and cell text match. Every expected address in the reviewed scope occurs exactly once |
| L1 Structure | Required tables and fields are present and valid, and no file changed after the manifest was written |
| L2 Meaning | Numbers, units and qualifiers follow from the reported text |
| L3 Lineage | Every link resolves, and every result has exactly one state |
| L4 Reproduce | The stated policy gives the same decisions again, from the record alone |

```bash
geochem-ml record my-record --db my.duckdb --licence "CC BY 4.0" --confidentiality public
geochem-ml validate my-record --sources lab-files/
```

Workbook L0 uses an independent [workbook-scope.json](examples/zambia/source/workbook-scope.json) beside the originals. It lists the source hash, sheet, inclusive ranges, separator rows and expected cell count. This inventory is reviewed against the source separately from the import layout. A record restricted to one project uses its matching workbooks and any unscoped workbooks. For a workbook shared across projects, supply ranges for the selected project only.

Missing, duplicate, unexpected or changed cells fail L0, including blank cells. A failed L0 prevents policy replay. Without the originals, or with matching Excel values but no independent inventory, L0 is reported as untested. A check cannot detect omissions outside the reviewed ranges. For CSV, reverse coverage is limited to recognised assay columns and sample IDs present in each recorded source. The [test certificates](conformance/README.md) let other readers check their CSV output.

Conformance says the record is faithful and complete. It does not say the laboratory was accurate, and it does not make data JORC, NI 43-101 or SAMREC compliant.

## Not covered yet

- Upper limits are known only where the lab printed `>`. Lower limits are read from CSV files only where the lab printed `<`, and from a limit row in Excel files.
- A follow-up assay is linked to its parent by sample and analyte, not by an explicit field.
- There is no field for sample preparation, including the grinding bowl, uncertainty, accreditation or a persistent sample ID such as IGSN.
- The manifest is not signed. Hashes show that a file changed after the manifest was written, not who wrote it.
- Readers cover wide CSVs, the documented ALS CSV layout and Excel workbooks with a declared layout. Laboratory APIs and fixed-width SIF files need adapters.
