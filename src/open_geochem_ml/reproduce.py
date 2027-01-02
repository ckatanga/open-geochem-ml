"""Write an evidence record from a database, and prove that its decisions can be made again."""

from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import pandas as pd

from open_geochem_ml import __version__
from open_geochem_ml.core.conformance import LevelReport, validate
from open_geochem_ml.core.record import SampleRole, read_record, write_record
from open_geochem_ml.policies.policy import DEFAULT, Policy
from open_geochem_ml.policies.resolve import to_ppm
from open_geochem_ml.store import GeochemStore

ROLES = {"crm": "crm", "blank": "blank", "duplicate": "field_duplicate", "pulp_duplicate": "pulp_duplicate"}
RULE_TABLES = ("methods", "crm_certificates", "blank_limits")  # what a policy needs besides results
SOURCE = ["source_file", "source_sha256", "source_row", "source_column"]


def save_record(
    store: GeochemStore, folder: Path, project_id: Optional[str] = None, policy: Policy = DEFAULT,
    licence: str = "All rights reserved", confidentiality: str = "private", allow_unranked: bool = False,
) -> Path:
    """Everything in scope goes in: controls, lab codes, unreadable cells and superseded results."""
    decided = store.decide(project_id, policy, allow_unranked=allow_unranked, allow_empty=True)
    everyone = store._table("samples")
    everyone = everyone[everyone["project_id"] == project_id] if project_id else everyone
    role = dict(zip(everyone["sample_id"], everyone["sample_type"].map(ROLES).fillna(SampleRole.ROUTINE.value)))
    unmeasured = store._table("unmeasured")
    if project_id:
        unmeasured = unmeasured[unmeasured["sample_id"].isin(role)]
    measured = to_ppm(decided.evidence).assign(status="reported")
    cells = pd.concat([measured, unmeasured], ignore_index=True)
    if cells.empty:
        raise ValueError("No source observations for this record")
    methods = store._table("methods")
    about = methods.set_index("method_code")

    def from_method(column: str) -> pd.Series:
        return cells["method_code"].map(about[column]).astype(object)

    results = pd.DataFrame({
        "result_id": cells["assay_id"], "sample_id": cells["sample_id"],
        "sample_role": cells["sample_id"].map(role).astype(object).fillna(SampleRole.UNKNOWN.value),
        "batch_id": cells["batch_id"], "analyte": cells["element"], "method_code": cells["method_code"],
        "repeat_no": cells["repeat_no"].astype("Int64"), "raw_value": cells["raw_value"], "raw_unit": cells["raw_unit"],
        "status": cells["status"], "qualifier": cells["qualifier"], "value_ppm": cells["value_ppm"].astype(float),
        "lower_limit_ppm": to_ppm(cells.assign(numeric_value=cells["lower_dl"]))["value_ppm"].astype(float),
        "code_meaning": cells["code_meaning"] if "code_meaning" in cells else None,
        "lab_name": from_method("lab_name"), "digestion": from_method("digestion_type"),
        "instrument": from_method("instrument"), "near_total": from_method("is_near_total").astype("boolean"),
        **{c: cells[c].astype("Int64") if c == "source_row" else cells[c] for c in SOURCE},
    }).sort_values("result_id", ignore_index=True)
    states = pd.concat([
        pd.DataFrame({"result_id": decided.evidence["assay_id"], "state": decided.states}),
        pd.DataFrame({"result_id": unmeasured["assay_id"], "state": "no_value"}),
    ]).sort_values("result_id", ignore_index=True)
    states["policy"] = policy.name
    batches = set(results["batch_id"])
    links = store._table("batch_links")
    links = links[links["batch_id"].isin(batches) & links["supersedes"].isin(batches)]
    tables = {
        "results": results, "samples": everyone, "batch_links": links, "decisions": decided.judged,
        "states": states, "flags": decided.flags, "qc": _in_scope(decided.qaqc, results), **{t: store._table(t) for t in RULE_TABLES},
    }
    links = store._table("als_rows")
    if project_id:
        links = links[links.sample_id.isin(role)]
    if len(links):
        tables["als_rows"] = links
    return write_record(folder, tables, {
        "generator": f"open-geochem-ml {__version__}", "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "project": project_id, "licence": licence, "confidentiality": confidentiality,
        "allow_unranked": allow_unranked, "policy": policy.record(), "identity_rule": "submission-v1",
    })


def _in_scope(qc: pd.DataFrame, results: pd.DataFrame) -> pd.DataFrame:
    return qc[qc["result_id"].isin(results["result_id"])].reset_index(drop=True)


def validate_record(folder: Path, sources: Optional[Path] = None) -> list[LevelReport]:
    """Run every level. Decisions are only replayed on evidence that is itself sound."""
    levels = validate(folder, sources)
    if levels[0].passed is not False and all(r.passed for r in levels[1:]):
        return [*levels, check_reproducible(folder)]
    return [*levels, LevelReport("L4 Reproduce", None, notes=["Not tested, because an earlier level failed."])]


def check_reproducible(folder: Path) -> LevelReport:
    """L4: rebuild a database from the record alone, apply its policy again and compare."""
    manifest, tables = read_record(folder)
    missing = [t for t in RULE_TABLES if t not in tables]
    if missing:
        return LevelReport("L4 Reproduce", None, notes=[f"Not tested. The record lacks {missing}."])
    stated = dict(manifest["policy"])
    digest = stated.pop("sha256", None)
    try:
        policy = Policy(**stated)
    except ValueError as exc:
        return LevelReport("L4 Reproduce", False, [f"The policy cannot be read: {exc}"])
    if policy.sha256 != digest:
        return LevelReport("L4 Reproduce", False, ["The policy does not match its own fingerprint."])
    results = tables["results"].rename(columns={"result_id": "assay_id", "analyte": "element"})
    measured = results[results["status"] == "reported"].assign(unit="ppm", upper_dl=None).rename(columns={"lower_limit_ppm": "lower_dl"})
    measured = measured.rename(columns={"value_ppm": "numeric_value"})
    with GeochemStore(":memory:") as store:
        for name, frame in (
            ("assays_raw", measured), ("unmeasured", results[results["status"] != "reported"]),
            *((t, tables[t]) for t in ("samples", "batch_links", *RULE_TABLES)),
        ):
            store.insert_table(name, frame)
        if "als_rows" in tables:
            store.insert_table("als_rows", tables["als_rows"])
        again = store.decide(manifest.get("project"), policy, allow_unranked=bool(manifest.get("allow_unranked")), allow_empty=True)
    keys = ["sample_id", "element"]
    problems = []
    for what, old, new, by in (
        ("decisions", tables["decisions"], again.judged, keys),
        ("states", tables["states"].query("state != 'no_value'")[["result_id", "state"]],
         pd.DataFrame({"result_id": again.evidence["assay_id"], "state": again.states}), ["result_id"]),
        ("QC checks", tables["qc"][["result_id", "qaqc_type", "pass_flag"]], again.qaqc[["result_id", "qaqc_type", "pass_flag"]], ["result_id"]),
    ):
        a, b = (_comparable(x, by) for x in (old, new))
        if a != b:
            problems.append(f"{len(set(a) ^ set(b))} {what} differ when the policy is applied again")
    return LevelReport("L4 Reproduce", not problems, problems)


def _comparable(table: pd.DataFrame, by: list[str]) -> list[tuple]:
    def plain(v: object) -> object:
        if pd.isna(v):
            return None
        return f"{v:.9g}" if isinstance(v, float) else str(v)

    return [tuple(plain(v) for v in row) for row in table[sorted(table.columns)].sort_values(by).itertuples(index=False, name=None)]
