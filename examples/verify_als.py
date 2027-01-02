"""Check Bacha's five published ALS CSVs against a separately counted matrix. See docs/als.md."""

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from openpyxl.utils import get_column_letter

from open_geochem_ml.core.als import read_als_csv
from open_geochem_ml.core.record import read_record
from open_geochem_ml.reproduce import save_record, validate_record
from open_geochem_ml.store import GeochemStore

# Rafael R. B. Bacha, Borealis V1, https://doi.org/10.5683/SP3/ABAXT8, Appendix 1.
# These are the original file digests, before any header changes or spreadsheet conversion.
SOURCES = {
    "SD20123810": "45374928c3590c0821df3a51773070563ec4e804be3d353eb094a52885fd27fe",
    "SD21171896": "1d670d742536e476f14a898396d5bd83319e89c14d0cf921db567e5b9be78647",
    "SD21180474": "0b2e83ec17d292774661565b2490120de4283f63fc4cc67c8fa794c75e54391b",
    "SD22015895": "9bf00b4cf4dd03e9f7ce5e11c24671b47dbbe7d0d0559936d4e22dc436d405ac",
    "SD21171896QC": "ea2c60958a12e6bf92a8c6fc67cba7c667af1de2723504a802a1060510d3cc32",
}


def inventory(name, data):
    """Walk the known layout directly. No importer's header, address or analyte helpers."""
    rows = list(csv.reader(io.StringIO(data.decode("cp1252"), newline="")))
    methods, names, units = rows[7:10]
    for line, row in enumerate(rows[10:], 11):
        for j, element in enumerate(names[1:], 1):
            if element in {"Pass2mm", "Pass75um", "Total"}:
                continue
            unit = "wt%" if units[j] == "%" else units[j]
            address = (name, line, "ALS:" + get_column_letter(j + 1))
            yield address, (row[0].strip(), methods[j], element, unit, row[j].strip())


def verify(archive: Path, folder: Path):
    expected = {}
    record = folder / "record"
    with ZipFile(archive) as src, GeochemStore(":memory:") as db:
        for stem, digest in SOURCES.items():
            section = "Quality control" if stem.endswith("QC") else "Certificates and raw results"
            file = folder / (stem + ".csv")
            data = src.read(f"Appendix 1/{section}/{file.name}")
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f"Unexpected version of {file.name}")
            expected.update(inventory(file.name, data))
            file.write_bytes(data)
            db.add_als(read_als_csv(file))
        save_record(db, record)

    levels = validate_record(record, folder)
    failures = {r.level: r.problems for r in levels if not r.passed}
    if failures or len(levels) != 5:
        raise ValueError(f"Record validation failed {failures}")
    _, tables = read_record(record)
    links = tables["als_rows"]
    if links.sample_id.nunique() != 179 or not links.relation.eq("unlinked").all() or len(tables["decisions"]):
        raise ValueError("An unconfirmed link or decision entered the record")
    cells = tables["results"].merge(links[["sample_id", "source_label", "kind"]], on="sample_id",
                                    how="left", validate="many_to_one")
    for r in cells.itertuples():
        key = (r.source_file, r.source_row, r.source_column)
        if expected.pop(key, None) != (r.source_label, r.method_code, r.analyte, r.raw_unit, r.raw_value):
            raise ValueError(f"Unexpected, duplicated or changed observation at {key}")
    if expected:
        raise ValueError(f"Missing {len(expected)} observations")

    rows = links[links.kind == "results"]
    cu = cells[(cells.kind == "results") & (cells.analyte == "Cu")]
    example = cu[cu.source_label == "14"].sort_values("batch_id")
    summary = {
        "submission_rows": len(rows), "qc_rows": len(links) - len(rows),
        "labels_in_multiple_jobs": int((rows.groupby("source_label").batch_id.nunique() > 1).sum()),
        "submission_cells": int((cells.kind == "results").sum()), "qc_cells": int((cells.kind == "qc").sum()),
        "statuses": cells.status.value_counts().to_dict(), "qualifiers": cells.qualifier.value_counts().to_dict(),
        "submission_copper_cells": len(cu), "label_14_copper_ppm": dict(zip(example.batch_id, example.value_ppm)),
        "decisions": len(tables["decisions"]), "passed": [r.level for r in levels],
    }
    if summary["label_14_copper_ppm"] != {"SD20123810": 749, "SD21171896": 1, "SD22015895": 1}:
        raise ValueError("Copper results for label 14 changed")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Original ZIP containing Appendix 1")
    with TemporaryDirectory() as tmp:
        print(json.dumps(verify(parser.parse_args().archive, Path(tmp)), indent=2))
