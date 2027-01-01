"""Rebuild the Luswishi Dome case study from the published v1 tables, offline."""

import argparse
import csv
import hashlib
import json
import shutil
import tempfile
from pathlib import Path

import geopandas as gpd
import pandas as pd
from docx import Document
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter
from pyproj import Transformer

from open_geochem_ml.duckdb_store import GeochemStore
from open_geochem_ml.generic_csv import parse_lab_csv
from open_geochem_ml.methods import AnalyticalMethod
from open_geochem_ml.sample_metadata import Sample
from open_geochem_ml.units import convert_to_ppm, parse_header

if __package__:
    from .inspect_lab_table import tidy
else:
    from inspect_lab_table import tidy

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "examples" / "luswishi"
PROJECT = "LUSWISHI"
BATCH = "A19-15556"
ROCK = "Whole rock geochemical data.xlsx"
GARNET = "Garnet line profiles.xlsx"
MINERALS = "Major minerals_all.xlsx"
# The collar table specifies UTM WGS84. Zone 35S is inferred from the study area.
UTM = "EPSG:32735"
# Keep possible transcription errors separate from deterministic formatting changes.
FORMAT_ALIASES = {"ZNADD000" + n: "ZNADD00" + n for n in "1245"}
REVIEW = {"MP40": "MP490", "CZC00D11": "CZCD0011"}


def check_sources(source: Path) -> dict[str, str]:
    digests = {}
    for line in (DATA / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        expected, filename = line.split("  ", 1)
        digest = hashlib.sha256((source / filename).read_bytes()).hexdigest()
        if digest != expected:
            raise ValueError(f"SHA-256 mismatch for {filename}. Supply the unmodified v1 file.")
        digests[filename] = digest
    return digests


def read_collars(source: Path) -> pd.DataFrame:
    table = Document(source / "Drill hole coordinates.docx").tables[0]
    cols = [
        "hole_id_raw",
        "easting_m",
        "northing_m",
        "total_depth_m",
        "inclination_deg",
        "azimuth_deg",
        "elevation_m",
    ]
    collars = pd.DataFrame(
        [[cell.text.strip() for cell in row.cells] for row in table.rows[1:]], columns=cols
    )
    for col in cols[1:]:
        collars[col] = pd.to_numeric(collars[col])
    collars.insert(0, "hole_id", collars.hole_id_raw.str.replace(" ", "", regex=False))
    collars["source_row"] = collars.index + 2
    if not collars.hole_id.is_unique:
        raise ValueError("Collar identifiers collide after spacing changes")
    transform = Transformer.from_crs(UTM, "EPSG:4326", always_xy=True)
    lon, lat = transform.transform(collars.easting_m.to_numpy(), collars.northing_m.to_numpy())
    collars["longitude"], collars["latitude"] = lon.round(8), lat.round(8)
    collars["source_crs_assumed"] = UTM
    if not (collars.longitude.between(26, 28) & collars.latitude.between(-14, -11)).all():
        raise ValueError("Transformed collar outside the Luswishi region")
    return collars


def read_logs(source: Path, collars: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    logs = pd.read_excel(source / "Drill logs.xlsx", usecols="A:E", engine="openpyxl")
    logs.columns = ["log_id", "from_m", "to_m", "lithology", "description"]
    logs["source_row"] = logs.index + 2
    logs["log_id"] = logs.log_id.ffill().str.strip()
    if logs.log_id.isna().any() or not ((logs.from_m >= 0) & (logs.to_m > logs.from_m)).all():
        raise ValueError("Log with missing hole ID or invalid downhole interval")
    ids = logs.log_id.replace(FORMAT_ALIASES)
    logs["hole_id"] = ids.where(ids.isin(collars.hole_id))
    logs["candidate_only"] = logs.log_id.map(REVIEW)
    logs["match"] = "format"
    logs.loc[logs.log_id.isin(collars.hole_id_raw), "match"] = "exact"
    logs.loc[logs.hole_id.isna(), "match"] = "unresolved"

    # Use the deepest previous end, including intervals nested in a longer one.
    ends = logs.groupby("log_id", sort=False).to_m.cummax()
    previous = ends.groupby(logs.log_id).shift().fillna(0)
    logs["gap_m"] = (logs.from_m - previous).clip(lower=0).round(3)
    logs["overlap_m"] = (
        (pd.concat([previous, logs.to_m], axis=1).min(axis=1) - logs.from_m).clip(lower=0).round(3)
    )
    by_hole = (
        logs.groupby("log_id", sort=False)
        .agg(
            hole_id=("hole_id", "first"),
            match=("match", "first"),
            candidate_only=("candidate_only", "first"),
            rows=("from_m", "size"),
            logged_end_m=("to_m", "max"),
            gaps_m=("gap_m", "sum"),
            overlaps_m=("overlap_m", "sum"),
        )
        .reset_index()
    )
    by_hole = by_hole.merge(
        collars[["hole_id", "total_depth_m"]], on="hole_id", how="left", validate="many_to_one"
    )
    by_hole["end_minus_total_m"] = (by_hole.logged_end_m - by_hole.total_depth_m).round(3)
    return logs, by_hole


def locate_samples(source: Path, collars: pd.DataFrame) -> tuple[list[Sample], pd.DataFrame]:
    # Table 1 gives a single depth. Do not invent from/to values or substitute log intervals.
    location = pd.read_csv(DATA / "sample-locations.csv")
    location["hole_id"] = location.paper_hole_id.str.replace(" ", "", regex=False)
    location = location.merge(collars, on="hole_id", how="left", validate="many_to_one")
    if not location.sample_depth_m.between(0, location.total_depth_m).all():
        raise ValueError("Unknown collar or sample depth outside the published drill hole")
    meta = pd.read_excel(source / ROCK, sheet_name="Recalculated", header=None, nrows=2)
    lith = {str(k).strip(): str(v).strip() for k, v in zip(meta.iloc[0, 1:], meta.iloc[1, 1:])}
    location["lithology_code"] = [lith[s] for s in location.sample_id]
    location["depth_source"] = "10.1016/j.jafrearsci.2021.104349 Table 1"
    samples = [
        Sample(
            sample_id=r.sample_id,
            project_id=PROJECT,
            sample_type="drill_core",
            longitude=r.longitude,
            latitude=r.latitude,
            elevation_m=r.elevation_m,
            hole_id=r.hole_id,
            lithology_code=r.lithology_code,
        )
        for r in location.itertuples()
    ]
    return samples, location


def read_rock(source: Path, out: Path):
    grid = pd.read_excel(source / ROCK, sheet_name="Raw data", header=None, dtype=object)
    if grid.iloc[0, 0] != f"Report Number: {BATCH}":
        raise ValueError("Unexpected laboratory report")
    wide, notes = tidy(grid)
    path = out / "assays.csv"
    wide.to_csv(path, index=False)
    parsed = parse_lab_csv(path, batch_id=BATCH, method_code="UNKNOWN")
    excluded = {"Total (%)", "Total2 (%)", "LOI2 (%)", "Fe2O3-recalculated (%)"}
    if (
        parsed.errors
        or parsed.skipped_missing
        or parsed.repeats
        or parsed.missing_unit_columns
        or set(parsed.ignored_columns) != excluded
    ):
        raise ValueError(
            f"Unexpected assay or metadata columns: {parsed.errors}, {parsed.ignored_columns}"
        )
    # Keep a source address and the stated detection limit for exact results too.
    records = {(a.sample_id, a.element): a for a in parsed.records}
    cells = []
    for j, column in enumerate(wide.columns[1:], start=1):
        spec = parse_header(column)
        limit = grid.iloc[4, j]
        for i, sample in enumerate(wide.SampleID, start=6):
            cell = f"{get_column_letter(j + 1)}{i + 1}"
            item = dict(
                sample_id=sample,
                source_cell=cell,
                reported_analyte=grid.iloc[2, j],
                reported_unit=grid.iloc[3, j],
                reported_limit=limit,
                method_code=grid.iloc[5, j],
                raw_value=str(grid.iloc[i, j]),
                element=None,
                assay_id=None,
            )
            if spec:
                a = records[sample, spec[0]]
                if a.method_code != item["method_code"] or a.raw_value != item["raw_value"].strip():
                    raise ValueError(f"Method or value changed at {cell}")
                if pd.notna(limit):
                    dl = convert_to_ppm(float(limit), a.raw_unit)
                    if a.lower_dl is not None and a.lower_dl != dl:
                        raise ValueError(f"Inconsistent reporting limit at {cell}")
                    a.lower_dl = dl
                item.update(element=a.element, assay_id=a.assay_id)
            cells.append(item)
    return parsed.records, pd.DataFrame(cells), notes


# Each mineral sheet is transposed. Read measured concentrations only, up to
# the Total row. The amphibole table does not explicitly state a unit.
# Sheet -> (sample ID row, first concentration row, mineral label row, position row)
LAYOUTS = {
    "Biotite": (1, 4, None, 2),
    "Muscovite": (1, 4, None, 2),
    "Plagioclase": (1, 4, None, 2),
    "Amphibole": (2, 5, 3, 4),
    "Other silicates": (1, 5, 2, 3),
    "Fe-Ti oxides": (1, 5, 2, 3),
}


def mineral_cells(source: Path):
    for file in (GARNET, MINERALS):
        wb = load_workbook(source / file, data_only=False)
        for sheet in wb:
            name = sheet.title.strip()
            if name == "No. oxygens":
                continue
            if file == GARNET:
                id_row, start, mineral_row, pos_row = None, 2, None, None
            else:
                id_row, start, mineral_row, pos_row = LAYOUTS[name]
            for row in sheet.iter_rows(min_row=start):
                analyte = str(row[0].value or "").strip()
                if analyte.casefold() == "total":
                    break
                if not analyte:
                    continue
                for c in row[1:]:
                    if c.value is None or c.data_type == "f":
                        continue
                    j = c.column
                    sid = sheet.cell(id_row, j).value if id_row else name.split()[0]
                    mineral = sheet.cell(mineral_row, j).value if mineral_row else name
                    yield dict(
                        source_file=file,
                        sheet=sheet.title,
                        source_cell=c.coordinate,
                        sample_id=str(sid).strip(),
                        source_column=c.column_letter,
                        mineral="Garnet" if file == GARNET else mineral,
                        position=sheet.cell(pos_row, j).value if pos_row else None,
                        method_code="EPMA",
                        analyte=analyte,
                        value=float(c.value),
                        unit=None if name == "Amphibole" else "wt%",
                    )
        wb.close()


def summarise(assays, items, notes, digests, qc_warnings):
    holes = items["log_review"]
    logs = items["lithology"]
    locations = items["sample_locations"]
    minerals = items["mineral_results"]
    cells = items["source_results"]
    return {
        "dataset": "10.17632/bdtfd4ksrr.1",
        "source_sha256": digests,
        "location_source": "10.1016/j.jafrearsci.2021.104349 Table 1",
        "project": PROJECT,
        "collars": len(items["collars"]),
        "log_rows": len(logs),
        "log_hole_matches": {k: int(v) for k, v in holes.match.value_counts().items()},
        "unresolved_log_ids": sorted(holes.loc[holes.hole_id.isna(), "log_id"]),
        "unresolved_log_rows": int(logs.hole_id.isna().sum()),
        "rows_with_gap": logs.loc[logs.gap_m > 0, "source_row"].tolist(),
        "rows_with_overlap": logs.loc[logs.overlap_m > 0, "source_row"].tolist(),
        "end_depth_mismatches": holes.loc[
            holes.end_minus_total_m.fillna(0) != 0, ["hole_id", "end_minus_total_m"]
        ].to_dict("records"),
        "samples": len(locations),
        "sampled_holes": int(locations.hole_id.nunique()),
        "report": BATCH,
        "source_result_cells": len(cells),
        "whole_rock_results": len(assays),
        "below_detection": sum(a.qualifier.value == "<" for a in assays),
        "cuo_below_detection": sum(a.element == "CuO" and a.qualifier.value == "<" for a in assays),
        "excluded_fields": sorted(
            cells.loc[cells.assay_id.isna(), "reported_analyte"].str.strip().unique()
        ),
        "mineral_results": len(minerals),
        "mineral_only_samples": sorted(set(minerals.sample_id) - set(locations.sample_id)),
        "mineral_results_without_units": int(minerals.unit.isna().sum()),
        "inspector": notes,
        "warnings": [
            *qc_warnings,
            "Collar coordinates only. WGS84 UTM zone 35S is inferred from the region.",
            "Sample depths are points. Interval boundaries and 3D sample locations are unknown.",
            "Unresolved log IDs are kept separate. Check log_review.csv for depth differences.",
            "CuO is copper oxide. No elemental Cu assay is present.",
            "Amphibole has no explicit unit. D485 has no corresponding whole-rock result.",
        ],
    }


def build(source: Path, out: Path) -> dict:
    digests = check_sources(source)
    collars = read_collars(source)
    logs, review = read_logs(source, collars)
    samples, location = locate_samples(source, collars)
    assays, cells, notes = read_rock(source, out)
    with (DATA / "methods.csv").open(encoding="utf-8", newline="") as f:
        methods = [AnalyticalMethod(**r) for r in csv.DictReader(f)]
    if {a.sample_id for a in assays} != {s.sample_id for s in samples}:
        raise ValueError("Every whole-rock sample must match a Table 1 location")
    if {a.method_code for a in assays} != {m.method_code for m in methods}:
        raise ValueError("Unrecognised laboratory method")
    items = {
        "collars": collars,
        "lithology": logs,
        "log_review": review,
        "sample_locations": location,
        "source_results": cells,
        "mineral_results": pd.DataFrame(mineral_cells(source)),
    }
    with GeochemStore(out / "luswishi.duckdb") as store:
        store.upsert_samples(samples)
        store.upsert_methods(methods)
        store.upsert_assays(assays)
        for name, frame in items.items():
            frame.to_csv(out / f"{name}.csv", index=False)
            store.con.register("context_table", frame)
            store.con.execute(f"CREATE TABLE {name} AS SELECT * FROM context_table")
            store.con.unregister("context_table")
        result = store.export_ml_geoparquet(out / "features.parquet", project_id=PROJECT)
        # Depth describes a point on the hole. Keep this separate from from_m/to_m.
        points = gpd.read_parquet(result.path).merge(
            location[["sample_id", "sample_depth_m"]], on="sample_id", validate="one_to_one"
        )
        points["geometry_basis"] = "collar"
        points.to_parquet(result.path, index=False, write_covering_bbox=True)
        cuo = store.con.execute("""
            SELECT a.sample_id, s.hole_id, s.sample_depth_m, s.lithology_code,
                   a.raw_value AS cuo_wt_pct, a.qualifier, a.numeric_value AS cuo_value_or_bound_ppm,
                   a.lower_dl AS cuo_limit_ppm, r.source_cell
            FROM assays_raw a JOIN sample_locations s USING (sample_id)
            JOIN source_results r ON a.assay_id = r.assay_id
            WHERE a.element = 'CuO' ORDER BY a.sample_id
        """).df()
        cuo.to_csv(out / "cuo.csv", index=False)

    counts = location.hole_id.value_counts()
    view = collars.assign(whole_rock_samples=collars.hole_id.map(counts).fillna(0).astype(int))
    geo = gpd.GeoDataFrame(
        view, geometry=gpd.points_from_xy(view.longitude, view.latitude), crs="EPSG:4326"
    )
    (out / "collars.geojson").write_text(
        geo.to_json(drop_id=True, indent=2) + "\n", encoding="utf-8"
    )
    report = summarise(assays, items, notes, digests, result.warnings)
    report["lab_controls"] = result.audit["qaqc"]
    report["methods_used"] = result.audit["methods_used"]
    (out / "summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    shutil.copyfile(DATA / "README.md", out / "SOURCES.md")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        type=Path,
        default=DATA / "source",
        help="Folder containing the five unchanged Mendeley v1 tables.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=ROOT / "output" / "luswishi",
        help="Dedicated directory for the generated case study.",
    )
    args = parser.parse_args()
    marker = args.out / "summary.json"
    if args.out.exists() and any(args.out.iterdir()):
        if (
            not marker.is_file()
            or json.loads(marker.read_text(encoding="utf-8")).get("project") != PROJECT
        ):
            parser.error("Select a new --out directory to avoid overwriting unrelated files.")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    # Complete and validate a fresh database before replacing any generated file.
    with tempfile.TemporaryDirectory(dir=args.out.parent) as work:
        report = build(args.source, Path(work))
        args.out.mkdir(exist_ok=True)
        for path in Path(work).iterdir():
            path.replace(args.out / path.name)
    print(
        f"{report['samples']} samples, {report['whole_rock_results']} whole-rock results, "
        f"{report['mineral_results']} mineral results, {report['log_rows']} log intervals."
    )
    for warning in report["warnings"]:
        print(f"  ! {warning}")
    print(f"Output: {args.out}")


if __name__ == "__main__":
    main()
