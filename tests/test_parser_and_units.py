from pathlib import Path

import pytest

from open_geochem_ml.core.lab_csv import parse_lab_csv, parse_raw_value
from open_geochem_ml.core.results import AssayQualifier, ConcentrationUnit
from open_geochem_ml.core.units import convert_to_ppm, parse_header, parse_unit


@pytest.mark.parametrize(
    ("raw_unit", "expected"),
    [
        ("ppm", ConcentrationUnit.PPM),
        ("PPB", ConcentrationUnit.PPB),
        ("%", ConcentrationUnit.WT_PCT),
        ("wt.%", ConcentrationUnit.WT_PCT),
        ("g/t", ConcentrationUnit.G_PER_T),
    ],
)
def test_parse_unit_aliases(raw_unit: str, expected: ConcentrationUnit) -> None:
    assert parse_unit(raw_unit) == expected


def test_convert_to_ppm() -> None:
    assert convert_to_ppm(500.0, ConcentrationUnit.PPB) == 0.5
    assert convert_to_ppm(2.5, ConcentrationUnit.WT_PCT) == 25000.0
    assert convert_to_ppm(12.0, ConcentrationUnit.G_PER_T) == 12.0


def test_parse_raw_value_qualifiers_and_missing() -> None:
    assert parse_raw_value("< 0.01") == (AssayQualifier.BELOW_DL, 0.01)
    assert parse_raw_value(">10000") == (AssayQualifier.ABOVE_DL, 10000.0)
    assert parse_raw_value("42.5") == (AssayQualifier.EXACT, 42.5)
    assert parse_raw_value("NSS") is None
    assert parse_raw_value("--") is None


def test_parse_lab_csv_end_to_end(tmp_path: Path) -> None:
    csv_file = tmp_path / "lab_export.csv"
    csv_file.write_text(
        "SampleID,Au_ppb,Cu_ppm,Fe_wt%\n"
        "S001,<5,420,4.5\n"
        "S002,1200,>10000,NSS\n"
        "S003,BAD_VAL,100,2.0\n",
        encoding="utf-8",
    )

    res = parse_lab_csv(csv_file, batch_id="B1", method_code="ME-MS61", normalize_to_ppm=True)

    assert len(res.records) == 7
    assert res.skipped_missing == 1
    assert len(res.errors) == 1  # BAD_VAL on S003

    au_s001 = next(r for r in res.records if r.sample_id == "S001" and r.element == "Au")
    assert au_s001.qualifier == AssayQualifier.BELOW_DL
    assert au_s001.numeric_value == 0.005
    assert au_s001.lower_dl == 0.005
    assert au_s001.unit == ConcentrationUnit.PPM


PPM, PCT = ConcentrationUnit.PPM, ConcentrationUnit.WT_PCT


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("Cu_ppm", ("Cu", PPM, None)),
        ("Cu ppm", ("Cu", PPM, None)),
        ("CU_PPM", ("Cu", PPM, None)),
        ("Cu (ppm)", ("Cu", PPM, None)),
        ("ME-MS61_Cu_ppm", ("Cu", PPM, "ME-MS61")),
        ("Au-AA23 Au ppm", ("Au", PPM, "Au-AA23")),
        ("Fe_wt.%", ("Fe", PCT, None)),
        ("SiO2 (%)", ("SiO2", PCT, None)),
        ("Cu", ("Cu", None, None)),
        ("TCu_%", ("Cu", PCT, None)),
        ("ASCu_%", ("CuAS", PCT, None)),
        ("ASCo_ppm", ("CoAS", PPM, None)),
        ("Cu_ME-ICP61_ppm", ("Cu", PPM, "ME-ICP61")),
        ("Cu recovery %", None),
        ("Depth_m", None),
        ("Sr87_ratio", None),
        ("Moisture_%", None),
        ("Comments", None),
    ],
)
def test_parse_header(header: str, expected: tuple | None) -> None:
    assert parse_header(header) == expected


def test_unloaded_columns_are_listed_and_repeats_kept(tmp_path: Path) -> None:
    csv_file = tmp_path / "x.csv"
    csv_file.write_text("SampleID,Cu ppm,Depth_m,Zn\nS1,400,3,9\nS1,900,4,9\n", encoding="utf-8")
    res = parse_lab_csv(csv_file, "B1", "M")
    assert res.ignored_columns == ["Depth_m"]
    assert res.missing_unit_columns == ["Zn"]
    assert [r.numeric_value for r in res.records] == [400, 900]
    assert len({r.assay_id for r in res.records}) == 2
    assert res.repeats == 1


def test_original_unit_is_kept(tmp_path: Path) -> None:
    csv_file = tmp_path / "x.csv"
    csv_file.write_text("SampleID,Cu_%\nS1,4.75\n", encoding="utf-8")
    record = parse_lab_csv(csv_file, "B1", "M").records[0]
    assert (record.raw_value, record.raw_unit, record.numeric_value) == ("4.75", PCT, 47500.0)


@pytest.mark.parametrize("bad", ["-0.01", "1,250", "abc"])
def test_ambiguous_values_are_refused(bad: str) -> None:
    with pytest.raises(ValueError):
        parse_raw_value(bad)


def test_leading_decimal_point() -> None:
    assert parse_raw_value("<.005") == (AssayQualifier.BELOW_DL, 0.005)
