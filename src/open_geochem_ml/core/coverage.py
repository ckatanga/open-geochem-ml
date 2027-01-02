"""Check workbook coordinates independently of the importer, including blanks and repeats."""

import re
from pathlib import Path
from typing import Literal, Optional

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from open_geochem_ml.core.workbook import cell_text

SCOPE_FILE = "workbook-scope.json"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SheetScope(_Strict):
    name: str = Field(min_length=1)
    ranges: list[str] = Field(min_length=1)
    skip_rows: list[int] = Field(default_factory=list)
    count: int = Field(gt=0)

    def addresses(self, book) -> set[tuple[str, int]]:
        from openpyxl.utils import get_column_letter, range_boundaries

        if self.name not in book.sheetnames:
            raise ValueError(f"Missing sheet {self.name}")
        sheet = book[self.name]
        max_row, max_col = sheet.max_row, sheet.max_column
        found = set()
        for span in self.ranges:
            if not re.fullmatch(r"[A-Z]+[1-9]\d*:[A-Z]+[1-9]\d*", span):
                raise ValueError(f"Invalid range {self.name}!{span}")
            left, top, right, bottom = range_boundaries(span)
            if not (left <= right <= max_col and top <= bottom <= max_row):
                raise ValueError(f"Range outside sheet {self.name}!{span}")
            for col in range(left, right + 1):
                column = f"{self.name}!{get_column_letter(col)}"
                for row in range(top, bottom + 1):
                    if row in self.skip_rows:
                        continue
                    if (column, row) in found:
                        raise ValueError(f"Overlapping ranges at {column}{row}")
                    found.add((column, row))
        if len(found) != self.count:
            raise ValueError(f"{self.name} declares {self.count} cells but the ranges cover {len(found)}")
        return found


class WorkbookScope(_Strict):
    file: str = Field(pattern=r"^[^/\\]+\.[xX][lL][sS][xX]$")
    sha256: str = Field(pattern="^[0-9a-f]{64}$")
    project: Optional[str] = None
    sheets: list[SheetScope] = Field(min_length=1)


class _Scope(_Strict):
    version: Literal[1]
    workbooks: list[WorkbookScope] = Field(min_length=1)


def read_scope(sources: Path, project: Optional[str]) -> dict[str, WorkbookScope]:
    path = sources / SCOPE_FILE
    if not path.is_file():
        return {}
    scope = _Scope.model_validate_json(path.read_bytes())
    found = {}
    for item in scope.workbooks:
        if item.file in found or len({s.name for s in item.sheets}) != len(item.sheets):
            raise ValueError(f"{item.file} repeats a workbook or sheet in {SCOPE_FILE}")
        found[item.file] = item
    return {k: v for k, v in found.items() if not project or v.project in (None, project)}


def compare_workbook(path: Path, part: pd.DataFrame, scope: Optional[WorkbookScope]) -> list[str]:
    from openpyxl import load_workbook

    book = load_workbook(path, data_only=True)
    try:
        expected = set()
        if scope:
            for sheet in scope.sheets:
                expected.update(sheet.addresses(book))
        problems, seen = [], set()
        for row in part.itertuples():
            addr = (row.source_column, row.source_row)
            label = f"{path.name} {row.source_column}{row.source_row}"
            if addr in seen:
                problems.append(f"{label}: duplicate cell")
                continue
            seen.add(addr)
            sheet, _, col = row.source_column.rpartition("!")
            if scope and addr not in expected:
                problems.append(f"{label}: unexpected cell outside {SCOPE_FILE}")
                continue
            if sheet not in book.sheetnames or not re.fullmatch("[A-Z]{1,3}", col):
                problems.append(f"{label}: invalid worksheet address")
                continue
            text = cell_text(book[sheet][f"{col}{row.source_row}"].value)
            if text != row.raw_value:
                problems.append(f"{label}: file has '{text}', record has '{row.raw_value}'")
        missing = expected - seen
        if missing:
            column, number = min(missing)
            problems.append(f"{path.name}: {len(missing)} missing cell(s), first at {column}{number}")
        return problems
    finally:
        book.close()
