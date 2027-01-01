"""
Read lab results from an Excel workbook whose layout somebody has declared.

Published and mine-lab workbooks differ in where they put headers, units and limits, and in what
their codes mean. 'nd' is 'not determined' in one file and 'not detected' in another. Nothing here
guesses: a layout file states the meaning, and an undeclared code stays unreadable.
"""

import hashlib
import json
import re
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

from open_geochem_ml.core.lab_csv import ParseResult, parse_raw_value
from open_geochem_ml.core.results import (
    AssayQualifier,
    AssayRaw,
    ConcentrationUnit,
    ResultStatus,
    Unmeasured,
)
from open_geochem_ml.core.units import convert_to_ppm, parse_analyte, parse_unit


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IdPart(_Strict):
    column: str = Field(pattern="^[A-Z]+$")
    pattern: Optional[str] = Field(None, description="Keep the first group of this regular expression.")
    replace: dict[str, str] = Field(default_factory=dict, description="Known spellings of one name.")


class Block(_Strict):
    """A run of rows that share headers, units and a method."""

    batch_id: str = Field(min_length=1)
    rows: tuple[int, int]
    header_row: int = Field(ge=1)
    unit_row: Optional[int] = Field(None, ge=1)
    unit: Optional[str] = Field(None, description="For a table with one unit stated in its title.")
    limit_row: Optional[int] = Field(None, ge=1, description="Row of lower detection limits.")
    methods: dict[str, str] = Field(description="Column range to method code, such as {'F:BA': 'BV-G1'}.")
    fraction: str = Field("", pattern="^([A-Z][A-Z0-9])?$", description="Suffix for a leach step, so it never merges with a total.")


class Layout(_Strict):
    id: str = Field(min_length=1)
    version: str = Field(min_length=1)
    about: str = ""
    sheet: str
    sample_prefix: str = ""
    sample_id: list[IdPart] = Field(min_length=1)
    blocks: list[Block] = Field(min_length=1)
    codes: dict[str, str] = Field(default_factory=dict, description="Lab code to meaning, as the file states it.")
    analytes: dict[str, str] = Field(default_factory=dict, description="Header spelling to analyte.")
    skip: list[str] = Field(default_factory=list, description="Headers that are not results, such as a total.")

    @classmethod
    def from_file(cls, path: str | Path) -> "Layout":
        return cls(**json.loads(Path(path).read_text(encoding="utf-8")))


def cell_text(value: object) -> str:
    """A cell as text. Excel stores 6.493 as 6.492999999999999, and that is what is kept."""
    return "" if value is None else str(value).strip()


def open_sheet(path: Path, sheet: str):
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise ImportError('Reading Excel files needs openpyxl: python -m pip install "open-geochem-ml[excel]"') from exc
    book = load_workbook(path, data_only=True, read_only=False)
    if sheet not in book.sheetnames:
        raise ValueError(f"{path.name} has no sheet '{sheet}'. It has {book.sheetnames}.")
    return book[sheet]


def _sample_id(sheet, row: int, layout: Layout) -> Optional[str]:
    parts = []
    for part in layout.sample_id:
        text = cell_text(sheet[f"{part.column}{row}"].value)
        text = part.replace.get(text, text)
        if part.pattern and text:
            found = re.search(part.pattern, text)
            text = found.group(1) if found else ""
        if not text:
            return None
        parts.append(text)
    return layout.sample_prefix + "-".join(parts)


def read_workbook(path: str | Path, layout: Layout) -> ParseResult:
    """Return every declared cell as a result or as an unmeasured cell, with its sheet, row and column."""
    from openpyxl.utils import column_index_from_string, get_column_letter

    path = Path(path)
    sheet = open_sheet(path, layout.sheet)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    res = ParseResult()
    seen: dict[tuple, int] = {}
    for block in layout.blocks:
        if (block.unit is None) == (block.unit_row is None):
            raise ValueError(f"{layout.id}/{block.batch_id}: give either 'unit' or 'unit_row'.")
        columns = []
        for span, method in block.methods.items():
            first, _, last = span.partition(":")
            for i in range(column_index_from_string(first), column_index_from_string(last or first) + 1):
                letter = get_column_letter(i)
                header = cell_text(sheet[f"{letter}{block.header_row}"].value)
                if not header or header in layout.skip:
                    continue
                analyte = layout.analytes.get(header) or parse_analyte(header)
                if analyte is None:
                    res.ignored_columns.append(f"{layout.sheet}!{letter} {header}")
                    continue
                unit = parse_unit(block.unit or cell_text(sheet[f"{letter}{block.unit_row}"].value))
                limit = sheet[f"{letter}{block.limit_row}"].value if block.limit_row else None
                limit = convert_to_ppm(float(limit), unit) if isinstance(limit, (int, float)) and limit > 0 else None
                name = f"{analyte}_{block.fraction}" if block.fraction else analyte
                columns.append((letter, name, unit, limit, method))

        for row in range(block.rows[0], block.rows[1] + 1):
            cells = [(c, cell_text(sheet[f"{c[0]}{row}"].value)) for c in columns]
            sample_id = _sample_id(sheet, row, layout)
            if sample_id is None:
                if any(text for _, text in cells):
                    res.errors.append(f"{layout.sheet} row {row}: results without a sample ID")
                continue
            for (letter, analyte, unit, limit, method), text in cells:
                _keep(res, seen, layout, block.batch_id, sample_id, analyte, method, text, unit, limit, dict(
                    source_file=path.name, source_sha256=digest, source_row=row, source_column=f"{layout.sheet}!{letter}",
                ))
    return res


def _keep(
    res: ParseResult, seen: dict, layout: Layout, batch: str, sample_id: str, analyte: str, method: str,
    text: str, unit: ConcentrationUnit, limit: Optional[float], source: dict,
) -> None:
    where = f"{source['source_column']}{source['source_row']}"
    common = dict(sample_id=sample_id, batch_id=batch, method_code=method, element=analyte, raw_value=text, raw_unit=unit, **source)
    meaning = layout.codes.get(text)
    try:
        parsed = None if meaning else parse_raw_value(text)
    except ValueError as exc:
        res.errors.append(f"{where} ({sample_id} {analyte}): {exc}")
        res.unmeasured.append(Unmeasured(
            assay_id="|".join([batch, sample_id, analyte, method, f"cell {where}"]), status=ResultStatus.UNREADABLE, **common,
        ))
        return
    if parsed is None:
        res.skipped_missing += 1
        res.unmeasured.append(Unmeasured(
            assay_id="|".join([batch, sample_id, analyte, method, f"cell {where}"]), status=ResultStatus.NOT_REPORTED,
            code_meaning=meaning, **common,
        ))
        return
    qualifier, number = parsed
    value = convert_to_ppm(number, unit)
    key = (batch, sample_id, analyte, method)
    seen[key] = seen.get(key, 0) + 1
    res.repeats += seen[key] > 1
    below = qualifier == AssayQualifier.BELOW_DL
    res.records.append(AssayRaw(
        assay_id="|".join([*key, str(seen[key])]), numeric_value=value, qualifier=qualifier, unit=ConcentrationUnit.PPM,
        repeat_no=seen[key], lower_dl=max(value, limit or 0) if below else limit,
        upper_dl=value if qualifier == AssayQualifier.ABOVE_DL else None, **common,
    ))
