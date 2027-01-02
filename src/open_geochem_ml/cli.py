import csv
import json
from pathlib import Path
from typing import Optional

import duckdb
import geopandas as gpd
import pandas as pd
import typer
from pydantic import BaseModel, ValidationError
from rich.console import Console
from rich.table import Table

from open_geochem_ml.apps.compositional import centered_log_ratio, impute_censored
from open_geochem_ml.apps.desurvey import Survey
from open_geochem_ml.core.als import read_als_csv
from open_geochem_ml.core.lab_csv import parse_lab_csv
from open_geochem_ml.core.methods import AnalyticalMethod
from open_geochem_ml.core.samples import Sample
from open_geochem_ml.core.units import ACID_SOLUBLE
from open_geochem_ml.core.workbook import Layout, read_workbook
from open_geochem_ml.policies import precision as grade_precision
from open_geochem_ml.policies.checks import batch_status
from open_geochem_ml.policies.policy import DEFAULT, Policy
from open_geochem_ml.policies.qaqc import BlankLimit, CRMCertificate
from open_geochem_ml.store import GeochemStore, UpsertResult

app = typer.Typer(
    name="geochem-ml",
    help="Turn lab assay files into an open record that any program can read and anyone can check.",
    no_args_is_help=True,
)
console = Console()
POLICY_OPTION = typer.Option(None, "--policy", help="JSON policy file. Leave out for the built-in defaults.")
DB_OPTION = typer.Option(Path("data/open_geochem.duckdb"), "--db", help="Path to DuckDB file.")


def _fail(message: str) -> typer.Exit:
    console.print("[red]Error:[/red]", message, markup=True, highlight=False)
    return typer.Exit(code=1)


def _warn(message: str) -> None:
    console.print("[yellow]![/yellow]", message, highlight=False)


def _report(name: str, res: UpsertResult) -> None:
    console.print(f"[green]✓[/green] {name}: {res.new} new, {res.changed} changed, {res.unchanged} unchanged.")


def _read_models(path: Path, model: type[BaseModel]) -> tuple[list, list[str]]:
    items, errors = [], []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        for idx, row in enumerate(csv.DictReader(f), start=2):
            clean = {k: v.strip() for k, v in row.items() if k and isinstance(v, str) and v.strip()}
            try:
                items.append(model(**clean))
            except ValidationError as exc:
                detail = "; ".join(e["msg"] if not e["loc"] else f"{e['loc'][0]}: {e['msg']}" for e in exc.errors())
                errors.append(f"Row {idx}: {detail}")
    return items, errors


def _show_errors(errors: list[str], what: str, outcome: str = "failed validation and were not loaded:") -> None:
    if errors:
        _warn(f"{len(errors)} {what} {outcome}")
        for err in errors[:5]:
            console.print("  -", err, markup=False, highlight=False)
        if len(errors) > 5:
            console.print(f"  ... and {len(errors) - 5} more")


def _open(db: Path, must_exist: bool = True) -> GeochemStore:
    if must_exist and not db.exists():
        raise _fail(f"Database not found at {db}")
    db.parent.mkdir(parents=True, exist_ok=True)
    try:
        return GeochemStore(db)
    except (RuntimeError, duckdb.Error) as exc:
        raise _fail(str(exc)) from exc


@app.command()
def ingest(
    db: Path = DB_OPTION,
    samples_csv: Optional[Path] = typer.Option(None, "--samples", help="Sample metadata CSV."),
    methods_csv: Optional[Path] = typer.Option(None, "--methods", help="Analytical methods CSV with rank_priority."),
    crms_csv: Optional[Path] = typer.Option(None, "--crms", help="Certified reference values CSV, in ppm."),
    blanks_csv: Optional[Path] = typer.Option(None, "--blank-limits", help="Highest acceptable blank values CSV, in ppm."),
    surveys_csv: Optional[Path] = typer.Option(None, "--surveys", help="Downhole surveys CSV: hole_id, depth_m, azimuth_deg, dip_deg (negative down)."),
    assays_csv: Optional[Path] = typer.Option(None, "--assays", help="Wide-format lab assay CSV."),
    batch_id: Optional[str] = typer.Option(None, "--batch-id", help="Lab job. Required for a flat CSV or an ALS file without a job header."),
    method_code: Optional[str] = typer.Option(None, "--method", help="Method code. Required for a flat CSV."),
    als: bool = typer.Option(False, "--als", help="Read an ALS method / SAMPLE / DESCRIPTION export."),
    als_links: Optional[Path] = typer.Option(None, "--als-links", help="Reviewed source row to sample mapping for this job."),
    write_links: Optional[Path] = typer.Option(None, "--write-links", help="Write a blank ALS link template and exit without loading."),
    layout_file: Optional[Path] = typer.Option(None, "--layout", help="JSON layout for an Excel workbook. It names the batch and methods."),
    supersedes: Optional[str] = typer.Option(None, "--supersedes", help="Batch that this corrected certificate replaces. Both are kept."),
    sample_id_col: str = typer.Option("SampleID", "--sample-id-col", help="Sample ID column in the assay CSV."),
    normalize_ppm: bool = typer.Option(True, "--normalize-ppm/--keep-units", help="Store assays in ppm."),
) -> None:
    """Validate and load samples, methods, reference materials and lab assays."""
    if not any((samples_csv, methods_csv, crms_csv, blanks_csv, surveys_csv, assays_csv)):
        raise _fail("Provide at least one of --samples, --methods, --crms, --blank-limits, --surveys or --assays.")
    if supersedes and not assays_csv:
        raise _fail("--supersedes needs --assays.")
    if layout_file and (not assays_csv or batch_id or method_code):
        raise _fail("--layout needs --assays, and names the batch and methods itself.")
    if (als_links or write_links) and not als:
        raise _fail("--als-links and --write-links require --als.")
    if als and (not assays_csv or layout_file or method_code or supersedes or not normalize_ppm or sample_id_col != "SampleID"):
        raise _fail("--als reads the original --assays file with methods, labels and units from the header.")
    if write_links and (als_links or any((samples_csv, methods_csv, crms_csv, blanks_csv, surveys_csv))):
        raise _fail("--write-links only prepares a template. Review and import in a separate step.")
    if assays_csv and not (layout_file or als) and not (batch_id and method_code):
        raise _fail("--assays needs --batch-id and --method, so results cannot overwrite another batch.")

    if write_links and assays_csv:
        try:
            read_als_csv(assays_csv, batch_id).write_template(write_links)
        except (ValueError, OSError) as exc:
            raise _fail(str(exc)) from exc
        console.print(f"Review the ALS source rows in {write_links}. No database changes made.")
        return

    with _open(db, must_exist=False) as store:
        try:
            for path, model, label, load in (
                (samples_csv, Sample, "Samples", store.upsert_samples),
                (methods_csv, AnalyticalMethod, "Methods", store.upsert_methods),
                (crms_csv, CRMCertificate, "Reference values", store.upsert_certificates),
                (blanks_csv, BlankLimit, "Blank limits", store.upsert_blank_limits),
                (surveys_csv, Survey, "Surveys", store.upsert_surveys),
            ):
                if path:
                    items, errors = _read_models(path, model)
                    _report(label, load(items))
                    _show_errors(errors, "row(s)")

            if assays_csv:
                if als:
                    res = read_als_csv(assays_csv, batch_id, als_links)
                    saved = store.add_als(res)
                    pending = store.con.execute(
                        "SELECT count(*) FROM als_rows WHERE source_sha256 = ? AND relation = 'unlinked'",
                        [res.links[0]["source_sha256"]],
                    ).fetchone()[0]
                    console.print(f"ALS job {res.links[0]['batch_id']}: {len(res.links)} rows, {pending} unlinked.")
                    if pending:
                        _warn("Unlinked submissions remain in the record and are excluded from model features.")
                else:
                    if layout_file:
                        res = read_workbook(assays_csv, Layout.from_file(layout_file))
                    else:
                        res = parse_lab_csv(assays_csv, batch_id, method_code, sample_id_col, normalize_ppm)
                    saved = store.add_assays(res.records, res.unmeasured, supersedes)
                _report("Assays", saved)
                console.print(f"  {res.skipped_missing} missing, {res.repeats} repeat result(s) kept separately.")
                if supersedes:
                    console.print(f"  {batch_id or 'The new batches'} supersedes {supersedes}. Both stay in the record.")
                if res.missing_unit_columns:
                    _warn(f"No unit in the header, so NOT loaded: {res.missing_unit_columns}")
                if res.ignored_columns:
                    _warn(f"Not assay columns, so ignored: {res.ignored_columns}")
                _show_errors(res.errors, "assay cell(s)", "could not be read as a result. They are kept as text and not used:")
        except (ValueError, OSError, ImportError) as exc:
            raise _fail(str(exc)) from exc


def _policy(path: Optional[Path]) -> Policy:
    if path is None:
        return DEFAULT
    try:
        return Policy.from_file(path)
    except (ValueError, OSError) as exc:
        raise _fail(f"{path}: {exc}") from exc


@app.command()
def policy(file: Optional[Path] = POLICY_OPTION) -> None:
    """Print a policy as JSON. Save it, give it your own id and version, and change the rules."""
    print(json.dumps(_policy(file).record(), indent=2))


@app.command()
def qaqc(db: Path = DB_OPTION, policy_file: Optional[Path] = POLICY_OPTION) -> None:
    """Judge every CRM, blank and duplicate, then each batch. Exits with code 2 if a batch fails."""
    rules = _policy(policy_file)
    with _open(db) as store:
        res = store.run_qaqc(rules)
    if res.empty:
        _warn("No QA/QC results. Load samples with type crm, blank, duplicate or pulp_duplicate.")
        return
    table = Table("Batch", "Element", "Method", "Type", "Sample", "Expected", "Measured", "z", "Result")
    warned = res["warn_flag"].eq(True).fillna(False).astype(bool)
    rank = res["pass_flag"].map({False: 0, True: 3}).fillna(1) - warned.astype(int)
    ordered = res.assign(k=rank).sort_values("k", kind="stable")
    for r in ordered.head(40).itertuples():
        if pd.isna(r.pass_flag):
            flag = "not judged"
        elif not r.pass_flag:
            flag = "[red]FAIL[/red]"
        else:
            beyond = not pd.isna(r.warn_flag) and bool(r.warn_flag)
            flag = "[yellow]pass, beyond 2 SD[/yellow]" if beyond else "pass"
        z = "" if pd.isna(r.z_score) else f"{r.z_score:.1f}"
        table.add_row(r.batch_id, r.element, r.method_code or "", r.qaqc_type, r.sample_id or "",
                      f"{r.expected_val:g}", f"{r.measured_val:g}", z, flag)
    console.print(table)
    failed = int(res["pass_flag"].eq(False).sum())
    console.print(f"{len(res)} checks, {failed} failed, {int(warned.sum())} CRM result(s) beyond 2 SD.")
    status = batch_status(res, rules)
    bad = status[status["status"] == "failed"]
    for r in bad.itertuples():
        console.print(f"[red]FAILED[/red] {r.batch_id} {r.element} {r.method_code}: {r.reason}", highlight=False)
    review = int(status["duplicates_to_review"].sum())
    if review:
        _warn(f"{review} duplicate pair(s) outside limits, too few or too rare to fail a batch. Review them.")
    if len(bad):
        raise typer.Exit(code=2)


@app.command()
def precision(
    db: Path = DB_OPTION,
    element: Optional[str] = typer.Option(None, "--element", help="Limit to one element."),
    edges: Optional[str] = typer.Option(None, "--edges", help="Grade bin edges in ppm, e.g. '100,1000,10000'."),
    bins: int = typer.Option(4, "--bins", help="Equal-count grade bins, when --edges is not given."),
    policy_file: Optional[Path] = POLICY_OPTION,
) -> None:
    """Grade-dependent duplicate precision: HARD by grade bin and a Thompson-Howarth fit."""
    with _open(db) as store:
        pairs = store.duplicate_pairs()
    if element:
        pairs = pairs[pairs["element"] == element]
    if pairs.empty:
        _warn("No uncensored duplicate pairs. Load samples of type duplicate or pulp_duplicate.")
        return
    try:
        cuts = [float(e) for e in edges.split(",")] if edges else None
    except ValueError as exc:
        raise _fail(f"--edges must be numbers separated by commas: {edges}") from exc

    rules = _policy(policy_file)
    binned = grade_precision.hard_by_grade(
        pairs, edges=cuts, n_bins=bins, limits={k.value: v / 2 for k, v in rules.duplicate_limits.items()},
        required_share=rules.duplicate_required_share, min_pairs=rules.duplicate_min_pairs,
    )
    table = Table("Element", "Method", "Type", "Grade bin (ppm)", "Pairs", "Median HARD", "90th pct", "Limit", "Within", "Result")
    for r in binned.itertuples():
        flag = "too few pairs" if pd.isna(r.pass_flag) else ("pass" if r.pass_flag else "[red]FAIL[/red]")
        table.add_row(r.element, r.method_code, r.qaqc_type, f"{r.min_ppm:g} to {r.max_ppm:g}", str(r.n_pairs),
                      f"{r.median_hard:.1%}", f"{r.p90_hard:.1%}", f"{r.hard_limit:.0%}", f"{r.share_within:.0%}", flag)
    console.print(table)

    fits = grade_precision.thompson_howarth(pairs)
    table = Table("Element", "Method", "Type", "Pairs", "s0 (ppm)", "k", "Precision at high grade", "Note")
    for r in fits.itertuples():
        fitted = not pd.isna(r.k)
        table.add_row(r.element, r.method_code, r.qaqc_type, str(r.n_pairs),
                      f"{r.s0_ppm:.3g}" if fitted else "", f"{r.k:.3f}" if fitted else "",
                      f"{r.high_grade_precision:.0%}" if fitted else "", r.note)
    console.print("Thompson-Howarth fit, sd = s0 + k x grade", table)
    failed = int(binned["pass_flag"].eq(False).sum())
    console.print(f"{len(pairs)} pairs, {len(binned)} grade bins, {failed} failed.")
    if failed:
        raise typer.Exit(code=2)


@app.command()
def export(
    output: Path = typer.Argument(..., help="Destination GeoParquet path."),
    db: Path = DB_OPTION,
    project_id: Optional[str] = typer.Option(None, "--project", help="Export a single project_id."),
    exclude_below_dl: bool = typer.Option(False, "--exclude-below-dl", help="Leave below-detection values blank."),
    failed_qaqc: Optional[str] = typer.Option(None, "--failed-qaqc", help="'exclude' drops assays from failed batches, with their follow-ups. 'require-pass' also drops unproven batches and failed duplicates. 'warn' keeps them for diagnosis."),
    conflicts: Optional[str] = typer.Option(None, "--conflicts", help="'exclude' quarantines contradictory values; 'warn' keeps them for diagnosis."),
    include_qc: bool = typer.Option(False, "--include-qc", help="Keep standards, blanks and duplicates in the output."),
    allow_unranked: bool = typer.Option(False, "--allow-unranked", help="Let methods without a distinct rank compete, by code order."),
    policy_file: Optional[Path] = POLICY_OPTION,
) -> None:
    """Export a GeoParquet feature table with a decisions file and an audit."""
    rules = _policy(policy_file)
    with _open(db) as store:
        try:
            res = store.export_ml_geoparquet(
                output, project_id, exclude_below_dl, include_qc, failed_qaqc, allow_unranked, conflicts, rules  # type: ignore[arg-type]
            )
        except ValueError as exc:
            raise _fail(str(exc)) from exc
    console.print(f"[green]✓[/green] {res.audit['samples']} samples -> {res.path}")
    console.print(f"  Every choice is explained in {res.decisions_path.name}. Summary in {res.audit_path.name}.")
    for w in res.warnings:
        _warn(w)


@app.command()
def record(
    folder: Path = typer.Argument(..., help="Folder for the record."),
    db: Path = DB_OPTION,
    project_id: Optional[str] = typer.Option(None, "--project", help="Record a single project_id."),
    policy_file: Optional[Path] = POLICY_OPTION,
    licence: str = typer.Option("All rights reserved", "--licence", help="Who may use the data, e.g. 'CC BY 4.0'."),
    confidentiality: str = typer.Option("private", "--confidentiality", help="e.g. 'private', 'public' or 'private until 2030-01-01'."),
    allow_unranked: bool = typer.Option(False, "--allow-unranked", help="Let methods without a distinct rank compete, by code order."),
) -> None:
    """Write the full evidence record: every lab cell, every decision and the policy behind it."""
    from open_geochem_ml.reproduce import save_record

    rules = _policy(policy_file)
    with _open(db) as store:
        try:
            path = save_record(store, folder, project_id, rules, licence, confidentiality, allow_unranked)
        except ValueError as exc:
            raise _fail(str(exc)) from exc
    rows = json.loads(path.read_text(encoding="utf-8"))["files"]["results.parquet"]["rows"]
    console.print(f"[green]✓[/green] {rows} lab cells -> {folder} ({confidentiality}, policy {rules.name})")


@app.command()
def validate(
    folder: Path = typer.Argument(..., help="Folder with an assay evidence record."),
    sources: Optional[Path] = typer.Option(None, "--sources", help="Folder with the lab's original files, to prove every cell."),
) -> None:
    """Check a record. Exit 2 on failure or if requested source coverage cannot be verified."""
    from open_geochem_ml.reproduce import validate_record

    if not (folder / "manifest.json").exists():
        raise _fail(f"No manifest.json in {folder}")
    try:
        levels = validate_record(folder, sources)
    except (ValueError, KeyError, OSError, duckdb.Error) as exc:
        raise _fail(f"The record cannot be read: {exc}") from exc
    for r in levels:
        verdict = "[yellow]not tested[/yellow]" if r.passed is None else ("[green]pass[/green]" if r.passed else "[red]FAIL[/red]")
        console.print(f"{r.level:<14}", verdict)
        for line in r.problems[:5]:
            console.print("   -", line, markup=False, highlight=False)
        if len(r.problems) > 5:
            console.print(f"   ... and {len(r.problems) - 5} more")
        for line in r.notes:
            console.print("   note:", line, markup=False, highlight=False)
    if any(r.passed is False for r in levels) or (sources is not None and levels[0].passed is None):
        raise typer.Exit(code=2)


@app.command()
def trace(
    sample_id: str = typer.Argument(..., help="Sample to look up."),
    element: Optional[str] = typer.Option(None, "--element", help="Limit to one element."),
    db: Path = DB_OPTION,
) -> None:
    """Show every lab result behind a sample, exactly as the lab reported it."""
    with _open(db) as store:
        rows = store.trace(sample_id, element)
    if rows.empty:
        raise _fail(f"No assays for {sample_id}.")
    table = Table(*rows.columns)
    for r in rows.itertuples(index=False):
        table.add_row(*["" if pd.isna(v) else str(v) for v in r])
    console.print(table)


@app.command()
def transform(
    input_parquet: Path = typer.Argument(..., help="GeoParquet file from `geochem-ml export`."),
    output_parquet: Path = typer.Argument(..., help="Output GeoParquet file with CLR features."),
    elements: str = typer.Option(..., "--elements", help="Comma-separated columns, e.g. 'Cu_ppm,Co_ppm,Fe_ppm'."),
    dl_json: Optional[Path] = typer.Option(None, "--dl-json", help="Fallback detection limits, for tables without qualifier columns."),
    method: str = typer.Option("multiplicative", "--method", help="'multiplicative' or 'simple'."),
    dl_factor: float = typer.Option(0.65, "--dl-factor", help="Detection limit multiplier."),
    missing: str = typer.Option("error", "--missing", help="Incomplete rows: 'error' or 'drop'."),
    drop_original: bool = typer.Option(False, "--drop-original", help="Drop raw element columns."),
) -> None:
    """Replace below-detection values and add Centered Log-Ratio (CLR) features."""
    if not input_parquet.exists():
        raise _fail(f"Input file not found: {input_parquet}")
    cols = [c.strip() for c in elements.split(",") if c.strip()]
    for part, whole in ACID_SOLUBLE.items():
        if {f"{part}_ppm", f"{whole}_ppm"} <= set(cols):
            raise _fail(f"{part} is part of {whole}, so using both counts the same metal twice. Choose one.")
    gdf = gpd.read_parquet(input_parquet)
    absent = [c for c in cols if c not in gdf]
    if absent:
        raise _fail(f"Columns not in {input_parquet.name}: {absent}")
    limits = json.loads(dl_json.read_text(encoding="utf-8")) if dl_json else None
    try:
        filled = impute_censored(gdf, cols, limits, method=method, dl_factor=dl_factor)  # type: ignore[arg-type]
        clr = centered_log_ratio(filled, cols, missing=missing)  # type: ignore[arg-type]
    except ValueError as exc:
        raise _fail(str(exc)) from exc

    # Reported concentrations stay as reported. Only the CLR columns use replaced values.
    clr[cols] = gdf.loc[clr.index, cols]
    for c in cols:
        if f"{c}_qual" in clr and (n := int((clr[f"{c}_qual"] == ">").sum())):
            _warn(f"{c}: {n} over-range value(s) used at their reported minimum.")
    if len(clr) < len(gdf):
        _warn(f"Dropped {len(gdf) - len(clr)} incomplete row(s) of {len(gdf)}.")
    if drop_original:
        clr = clr.drop(columns=cols)
    output_parquet.parent.mkdir(parents=True, exist_ok=True)
    clr.reset_index(drop=True).to_parquet(output_parquet, write_covering_bbox="bbox" not in clr)
    console.print(f"[green]✓[/green] {len(clr)} samples, {len(cols)} CLR features -> {output_parquet}")


@app.command()
def model(
    features: Path = typer.Argument(..., help="GeoParquet file from `geochem-ml export`, with drill intervals."),
    target: str = typer.Option("Cu_ppm", "--target", help="Grade column to predict."),
    target_method: Optional[str] = typer.Option(None, "--target-method", help="Restrict the target to one analytical method."),
    cutoff: float = typer.Option(..., "--cutoff", help="Ore cutoff in ppm, e.g. 5000 for 0.5%."),
    block: float = typer.Option(500.0, "--block", help="Block size in metres for the step-out split."),
    folds: int = typer.Option(5, "--folds", min=2, help="Cross-validation folds."),
    report: Optional[Path] = typer.Option(None, "--report", help="Write the scores to a JSON file."),
) -> None:
    """Score a baseline ore model on unseen holes, against inverse-distance weighting."""
    from open_geochem_ml.apps.baseline import evaluate_baseline

    if not features.exists():
        raise _fail(f"Input file not found: {features}")
    gdf = gpd.read_parquet(features)
    absent = [c for c in (target, "cv_group", "mid_elev_m") if c not in gdf]
    if absent:
        raise _fail(f"Columns not in {features.name}: {absent}")
    try:
        res = evaluate_baseline(gdf, target, cutoff, folds=folds, block_m=block, target_method=target_method)
    except ImportError as exc:
        raise _fail('This command needs scikit-learn: python -m pip install "open-geochem-ml[ml]"') from exc
    except ValueError as exc:
        raise _fail(str(exc)) from exc
    about = res.scores.attrs
    if about.get("target_method"):
        console.print(f"Target method: {about['target_method']}", markup=False)
    else:
        _warn("No target method column. Method comparability could not be checked.")
    console.print(f"{about['n_intervals']} intervals, {about['n_holes']} holes, {about['ore_share']:.1%} at or above {cutoff:g} ppm.")
    table = Table("Held out", "Predictor", "Average precision", "Range over repeats", "ROC AUC", "Ore found in top 10%")
    for r in res.scores.itertuples():
        table.add_row(r.split, r.predictor, f"{r.average_precision:.3f}", f"{r.lowest:.3f} to {r.highest:.3f}", f"{r.roc_auc:.3f}", f"{r.capture_top_10pct:.0%}")
    console.print(table)
    console.print(f"A random guess scores {about['ore_share']:.3f} average precision and finds 10% of ore.")
    for split, g in res.gain.items():
        if split != "random":
            verdict = "better than" if g["low"] > 0 else ("worse than" if g["high"] < 0 else "not clearly different from")
            console.print(f"By {split}: the model is {verdict} {g['rival']} ({g['gain']:+.3f}, 95% interval {g['low']:+.3f} to {g['high']:+.3f}).")
    _warn("The random split leaks: neighbouring intervals sit on both sides. Do not quote it.")
    if report:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps({**about, "cutoff_ppm": cutoff, "block_m": block, "scores": res.scores.to_dict("records"), "gain": res.gain}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    app()
