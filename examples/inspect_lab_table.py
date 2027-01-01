"""
Turn a published geochemistry table into a lab CSV that `geochem-ml ingest --assays` accepts,
and report what the parser would load, skip or refuse.

Papers and data repositories often print samples as columns and analytes as rows, put units in a
separate row, and add 'Total' or blank lines. This script handles those cases, writes one CSV per
sheet and parses it without touching a database.

    python examples/inspect_lab_table.py "Whole rock geochemical data.xlsx" --out real-data/

Reading .xlsx files needs openpyxl (`python -m pip install openpyxl`). CSV files need nothing extra.
"""

import argparse
import re
from pathlib import Path

import pandas as pd

from open_geochem_ml.core.lab_csv import parse_lab_csv
from open_geochem_ml.core.units import UNIT_ALIASES, parse_header

UNIT_CELL = re.compile(r"^\(?\s*(" + "|".join(re.escape(u) for u in UNIT_ALIASES) + r")\s*\)?$", re.I)


def _text(value: object) -> str:
    return "" if pd.isna(value) else str(value).strip()


def _assay_like(cells: list[str]) -> int:
    return sum(parse_header(c) is not None for c in cells if c)


def tidy(raw: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """Return a wide table with SampleID first, plus notes on what was changed."""
    notes: list[str] = []
    grid = raw.map(_text)
    grid = grid.loc[(grid != "").any(axis=1), (grid != "").any(axis=0)].reset_index(drop=True)
    if grid.empty:
        return pd.DataFrame(), ["Skipped empty sheet."]
    grid.columns = range(grid.shape[1])
    if _assay_like(grid.iloc[:, 0].tolist()) > max(_assay_like(r) for r in grid.head(10).values.tolist()):
        grid = grid.T.reset_index(drop=True)
        grid.columns = range(grid.shape[1])
        notes.append("Samples were in columns, so the table was transposed.")

    scores = [_assay_like(row) for row in grid.head(15).values.tolist()]
    header_at = max(range(len(scores)), key=scores.__getitem__)
    header = grid.iloc[header_at].tolist()
    body = grid.iloc[header_at + 1:]
    units = body.iloc[0].tolist() if len(body) else []
    if units and sum(bool(UNIT_CELL.match(u)) for u in units) >= 2:
        header = [f"{h} ({UNIT_CELL.match(u).group(1)})" if h and UNIT_CELL.match(u) else h
                  for h, u in zip(header, units)]
        body = body.iloc[1:]
        notes.append("Units were in their own row and were joined to the headers.")

    # Some certificates have one analytical method per column. Treat only the
    # leading metadata block as special, so a later sample ID remains a sample.
    while len(body) and body.iloc[0, 0].casefold() in {"analysis method", "detection limit", "dl"}:
        label, *values = body.iloc[0].tolist()
        if label.casefold() == "analysis method":
            for i, method in enumerate(values, start=1):
                spec = parse_header(header[i])
                if method and spec and spec[1] and not spec[2]:
                    header[i] = f"{method}_{header[i]}"
            notes.append("Analysis methods were attached to the assay headers.")
        else:
            notes.append("Detection limits are metadata. The wide CSV retains explicit < and > bounds.")
        body = body.iloc[1:]

    table = pd.DataFrame(body.values, columns=range(len(header)))
    # The sample ID column is the non-assay column named like one, or the fullest one.
    others = [i for i, h in enumerate(header) if parse_header(h) is None]
    named = [i for i in others if re.search(r"(?i)sample|\bid\b", header[i])]
    filled = {i: int((table[i] != "").sum()) for i in others}
    id_col = named[0] if named else max(filled, key=filled.get)
    keep = [i for i in range(len(header)) if i == id_col or filled.get(i, 1) > 0]
    if len(keep) < len(header):
        notes.append("Empty label columns were removed.")
    header[id_col] = "SampleID"
    table = table[keep]
    table.columns = [header[i] or f"column_{i}" for i in keep]
    if table.columns.has_duplicates:
        return pd.DataFrame(), ["Skipped ambiguous sheet with repeated headers. Select one block."]
    table = table[table["SampleID"] != ""]
    dropped = table["SampleID"].str.fullmatch(r"(?i)total|sum|mean|average|min|max|dl|detection limit")
    if dropped.any():
        notes.append(f"Summary rows removed: {sorted(table.loc[dropped, 'SampleID'])}")
    return table[~dropped], notes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("path", type=Path)
    parser.add_argument("--out", type=Path, default=Path("real-data"))
    parser.add_argument("--method", default="UNKNOWN", help="Method code to record, e.g. XRF-FUS.")
    args = parser.parse_args()

    if args.path.suffix.lower() in (".xlsx", ".xlsm", ".xls"):
        sheets = pd.read_excel(args.path, sheet_name=None, header=None, dtype=object)
    else:
        sheets = {args.path.stem: pd.read_csv(args.path, header=None, dtype=object)}
    args.out.mkdir(parents=True, exist_ok=True)

    for name, raw in sheets.items():
        print(f"\n== {name}")
        table, notes = tidy(raw)
        for note in notes:
            print("  -", note)
        if table.empty:
            continue
        out = args.out / f"{re.sub(r'[^A-Za-z0-9_-]+', '_', str(name))}.csv"
        table.to_csv(out, index=False)
        res = parse_lab_csv(out, batch_id=out.stem, method_code=args.method)
        print(f"  {len(table)} samples -> {out}")
        print(f"  {len(res.records)} values loaded, {res.skipped_missing} empty, {len(res.errors)} refused")
        print(f"  Analytes: {sorted({r.element for r in res.records})}")
        qualified = [r for r in res.records if r.qualifier.value != "="]
        print(f"  Censored values: {len(qualified)} ({sum(r.qualifier.value == '>' for r in qualified)} over-range)")
        if res.missing_unit_columns:
            print(f"  No unit, NOT loaded: {res.missing_unit_columns}")
        if res.ignored_columns:
            print(f"  Not assay columns: {res.ignored_columns}")
        for err in res.errors[:5]:
            print("  !", err)


if __name__ == "__main__":
    main()
