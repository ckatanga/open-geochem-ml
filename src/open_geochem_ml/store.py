import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Literal, Optional

import duckdb
import geopandas as gpd
import numpy as np
import pandas as pd
from pydantic import BaseModel

from open_geochem_ml.apps.desurvey import Survey, place_intervals
from open_geochem_ml.core.als import PREFIX, ALSImport, source_id, verify_links
from open_geochem_ml.core.methods import AnalyticalMethod, InstrumentType
from open_geochem_ml.core.results import AssayRaw, Unmeasured
from open_geochem_ml.core.samples import QC_SAMPLE_TYPES, Sample
from open_geochem_ml.core.units import ACID_SOLUBLE
from open_geochem_ml.policies import precision
from open_geochem_ml.policies.checks import STATUS_KEYS, batch_status, evaluate
from open_geochem_ml.policies.policy import DEFAULT, Policy
from open_geochem_ml.policies.qaqc import BlankLimit, CRMCertificate, QAQCBatch
from open_geochem_ml.policies.resolve import RESULT_SEPARATOR, apply_qaqc, resolve, to_ppm
from open_geochem_ml.policies.screens import screen

SCHEMA_VERSION = 2
QC_TYPES = {t.value for t in QC_SAMPLE_TYPES}
GRADE_SHIFT_WARNING = 0.10  # relative change in mean or median grade caused by exclusions
MAX_SOLUBLE_RATIO = 1.05  # allows for assay noise
GRID_DEGREES = 0.01  # about 1.1 km, used to group surface samples for validation

# table -> (model, primary key columns)
TABLES: dict[str, tuple[type[BaseModel], tuple[str, ...]]] = {
    "samples": (Sample, ("sample_id",)),
    "methods": (AnalyticalMethod, ("method_code",)),
    "crm_certificates": (CRMCertificate, ("crm_id", "element", "method_code")),
    "blank_limits": (BlankLimit, ("element", "method_code")),
    "surveys": (Survey, ("hole_id", "depth_m")),
}

SCHEMA_SQL = """
    CREATE TABLE IF NOT EXISTS samples (
        sample_id VARCHAR PRIMARY KEY, project_id VARCHAR NOT NULL, sample_type VARCHAR NOT NULL,
        latitude DOUBLE, longitude DOUBLE, elevation_m DOUBLE,
        hole_id VARCHAR, from_m DOUBLE, to_m DOUBLE,
        crm_id VARCHAR, parent_sample_id VARCHAR,
        lithology_code VARCHAR, alteration_code VARCHAR, sampled_date DATE
    );
    CREATE TABLE IF NOT EXISTS methods (
        method_code VARCHAR PRIMARY KEY, lab_name VARCHAR NOT NULL,
        digestion_type VARCHAR NOT NULL, instrument VARCHAR NOT NULL,
        rank_priority INTEGER NOT NULL, is_near_total BOOLEAN
    );
    CREATE TABLE IF NOT EXISTS assays_raw (
        assay_id VARCHAR PRIMARY KEY, sample_id VARCHAR NOT NULL, batch_id VARCHAR NOT NULL,
        method_code VARCHAR NOT NULL, element VARCHAR NOT NULL,
        raw_value VARCHAR NOT NULL, raw_unit VARCHAR NOT NULL,
        numeric_value DOUBLE NOT NULL, qualifier VARCHAR NOT NULL, unit VARCHAR NOT NULL,
        repeat_no INTEGER NOT NULL, lower_dl DOUBLE, upper_dl DOUBLE,
        source_file VARCHAR, source_sha256 VARCHAR, source_row INTEGER, source_column VARCHAR
    );
    CREATE TABLE IF NOT EXISTS unmeasured (
        assay_id VARCHAR PRIMARY KEY, sample_id VARCHAR NOT NULL, batch_id VARCHAR NOT NULL,
        method_code VARCHAR NOT NULL, element VARCHAR NOT NULL,
        raw_value VARCHAR NOT NULL, raw_unit VARCHAR NOT NULL, status VARCHAR NOT NULL, code_meaning VARCHAR,
        source_file VARCHAR, source_sha256 VARCHAR, source_row INTEGER, source_column VARCHAR
    );
    CREATE TABLE IF NOT EXISTS als_rows (
        batch_id VARCHAR NOT NULL, kind VARCHAR NOT NULL, source_file VARCHAR NOT NULL,
        source_sha256 VARCHAR NOT NULL, source_row INTEGER NOT NULL, source_label VARCHAR NOT NULL,
        sample_id VARCHAR NOT NULL, relation VARCHAR NOT NULL, reference VARCHAR NOT NULL,
        PRIMARY KEY (batch_id, kind, source_row)
    );
    CREATE TABLE IF NOT EXISTS batch_links (
        batch_id VARCHAR NOT NULL, supersedes VARCHAR NOT NULL, PRIMARY KEY (batch_id, supersedes)
    );
    CREATE TABLE IF NOT EXISTS crm_certificates (
        crm_id VARCHAR NOT NULL, element VARCHAR NOT NULL,
        certified_ppm DOUBLE NOT NULL, sd_ppm DOUBLE NOT NULL,
        method_code VARCHAR NOT NULL, PRIMARY KEY (crm_id, element, method_code)
    );
    CREATE TABLE IF NOT EXISTS blank_limits (
        element VARCHAR NOT NULL, max_ppm DOUBLE NOT NULL,
        method_code VARCHAR NOT NULL, PRIMARY KEY (element, method_code)
    );
    CREATE TABLE IF NOT EXISTS surveys (
        hole_id VARCHAR NOT NULL, depth_m DOUBLE NOT NULL, azimuth_deg DOUBLE NOT NULL,
        dip_deg DOUBLE NOT NULL, method VARCHAR, PRIMARY KEY (hole_id, depth_m)
    );
    CREATE TABLE IF NOT EXISTS qaqc_results (
        batch_id VARCHAR NOT NULL, lab_job_id VARCHAR NOT NULL, qaqc_type VARCHAR NOT NULL,
        element VARCHAR NOT NULL, method_code VARCHAR, sample_id VARCHAR, crm_id VARCHAR,
        expected_val DOUBLE NOT NULL, expected_sd DOUBLE, measured_val DOUBLE NOT NULL,
        lower_dl DOUBLE, tolerance DOUBLE, z_score DOUBLE, pass_flag BOOLEAN, warn_flag BOOLEAN,
        analyzed_date DATE, result_id VARCHAR
    );
"""


@dataclass
class UpsertResult:
    new: int = 0
    changed: int = 0
    unchanged: int = 0

    @property
    def total(self) -> int:
        return self.new + self.changed + self.unchanged


@dataclass
class Decided:
    """What a policy makes of the evidence."""

    samples: pd.DataFrame
    evidence: pd.DataFrame  # every lab result in scope, unchanged
    decisions: pd.DataFrame  # one chosen value per sample and element
    judged: pd.DataFrame  # the same plus conflicts that were left out
    states: pd.Series  # what became of each lab result, by evidence row
    qaqc: pd.DataFrame
    flags: pd.DataFrame  # signs of lost or altered results, for a person to check
    summary: dict
    warnings: list[str]


@dataclass
class ExportResult:
    path: Path
    decisions_path: Path
    audit_path: Path
    audit: dict
    warnings: list[str] = field(default_factory=list)


class GeochemStore:
    """
    Manages a local DuckDB repository for standardized geochemical data
    and exports GeoParquet files for ML workflows. Needs no DuckDB extensions,
    so it works offline.
    """

    def __init__(self, db_path: str | Path = "geochem.duckdb") -> None:
        self.db_path = str(db_path)
        self.con = duckdb.connect(self.db_path)
        self._init_schema()

    def _init_schema(self) -> None:
        self.con.execute("CREATE TABLE IF NOT EXISTS schema_info (version INTEGER)")
        row = self.con.execute("SELECT max(version) FROM schema_info").fetchone()
        tables = {r[0] for r in self.con.execute("SELECT table_name FROM duckdb_tables()").fetchall()}
        if row[0] is None and "assays_raw" in tables:
            self.con.execute("DROP TABLE schema_info")
            self.con.close()
            raise RuntimeError(
                f"{self.db_path} was made by version 0.1 and lacks repeat and unit records. "
                "Load the original lab files into a new database."
            )
        self.con.execute(SCHEMA_SQL)
        # Older databases only need the new columns. Their results have no source cell recorded.
        for table, column in (
            ("qaqc_results", "warn_flag BOOLEAN"), ("qaqc_results", "result_id VARCHAR"),
            ("assays_raw", "source_file VARCHAR"), ("assays_raw", "source_sha256 VARCHAR"),
            ("unmeasured", "code_meaning VARCHAR"), ("assays_raw", "source_row INTEGER"), ("assays_raw", "source_column VARCHAR"),
        ):
            self.con.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column}")
        self.con.execute("ALTER TABLE methods ALTER COLUMN is_near_total DROP NOT NULL")
        if row[0] is None:
            self.con.execute("INSERT INTO schema_info VALUES (?)", [SCHEMA_VERSION])
        elif row[0] != SCHEMA_VERSION:
            raise RuntimeError(f"{self.db_path} uses schema version {row[0]}, expected {SCHEMA_VERSION}.")

    # ---------- loading ----------

    def _columns(self, table: str) -> list[str]:
        return [r[0] for r in self.con.execute(f"DESCRIBE {table}").fetchall()]

    def _frame(self, table: str, items: Iterable[BaseModel]) -> pd.DataFrame:
        rows = [i.model_dump(mode="json") for i in items]
        return pd.DataFrame(rows, columns=self._columns(table)).astype(object)

    def _upsert(self, table: str, items: Iterable[BaseModel]) -> UpsertResult:
        frame = self._frame(table, items)
        return UpsertResult() if frame.empty else self._upsert_frame(table, frame, TABLES[table][1])

    def _upsert_frame(self, table: str, frame: pd.DataFrame, keys: tuple[str, ...]) -> UpsertResult:
        if table in ("crm_certificates", "blank_limits"):
            frame["method_code"] = frame["method_code"].fillna("")
        repeated = frame.duplicated(list(keys), keep=False)
        if repeated.any():
            examples = frame.loc[repeated, list(keys)].drop_duplicates().head(3).to_dict("records")
            raise ValueError(f"Duplicate keys in the data for '{table}': {examples}")

        frame = frame.where(frame.notna(), None)
        self.con.register("incoming_raw", frame)
        types = {r[0]: r[1] for r in self.con.execute(f"DESCRIBE {table}").fetchall()}
        cast = ", ".join(f'CAST("{c}" AS {types[c]}) AS "{c}"' for c in frame.columns)
        self.con.execute(f"CREATE OR REPLACE TEMP TABLE incoming AS SELECT {cast} FROM incoming_raw")
        self.con.unregister("incoming_raw")
        on = " AND ".join(f"t.{k} = i.{k}" for k in keys)
        differs = " OR ".join(f't."{c}" IS DISTINCT FROM i."{c}"' for c in frame.columns)
        matched, changed = self.con.execute(
            f"SELECT count(*), count(*) FILTER (WHERE {differs}) FROM incoming i JOIN {table} t ON {on}"
        ).fetchone()
        self.con.execute(f"INSERT OR REPLACE INTO {table} BY NAME SELECT * FROM incoming")
        return UpsertResult(len(frame) - matched, changed, matched - changed)

    def upsert_samples(self, samples: Iterable[Sample]) -> UpsertResult:
        """Sample IDs are unique across the database, so an ID cannot move to another project."""
        samples = list(samples)
        if any(s.sample_id.startswith(PREFIX) for s in samples):
            raise ValueError("ALS: identifiers are reserved for unlinked submissions. Supply a reviewed field ID.")
        owner = dict(self.con.execute("SELECT sample_id, project_id FROM samples").fetchall())
        clash = [s.sample_id for s in samples if owner.get(s.sample_id, s.project_id) != s.project_id]
        if clash:
            raise ValueError(
                f"{len(clash)} sample ID(s) already belong to another project, e.g. {clash[:3]}. Nothing was "
                "loaded. Add a project prefix to the IDs, or use one database per project."
            )
        return self._upsert("samples", samples)

    def upsert_surveys(self, surveys: Iterable[Survey]) -> UpsertResult:
        return self._upsert("surveys", surveys)

    def add_als(self, report: ALSImport) -> UpsertResult:
        """Commit a whole certificate and its identity review in one transaction."""
        links = pd.DataFrame(report.links)
        if links.empty:
            raise ValueError("Missing ALS row inventory")
        # Persist stable source identities. The review only changes the separate mapping.
        keys = {r.source_row: source_id(r.batch_id, r.kind, r.source_row, r.source_label)
                for r in links.itertuples()}
        if len(keys) != len(links) or links.source_sha256.nunique() != 1 or links.batch_id.nunique() != 1:
            raise ValueError("Supply a single ALS certificate with exactly one entry per source row")

        def original(records):
            for record in records:
                key = keys.get(record.source_row)
                if key is None or record.assay_id != f"{key}:{record.source_column}":
                    raise ValueError("ALS cell does not match its source identity")
                yield record.model_copy(update={"sample_id": key})

        return self.add_assays(original(report.records), original(report.unmeasured), als_rows=links)

    def _register_als(self, rows: pd.DataFrame, methods: set[str]) -> None:
        saved = self._table("als_rows")
        first = rows.iloc[0]
        same = saved[(saved.batch_id == first.batch_id) & (saved.kind == first.kind)]
        if len(same):
            if set(rows.source_row) != set(same.source_row):
                raise ValueError("ALS row inventory changed")
            old = same.set_index("source_row").to_dict("index")
            changes = []
            for item in rows.to_dict("records"):
                prior = old[item["source_row"]]
                if any(prior[k] != item[k] for k in ("source_file", "source_sha256", "source_label")):
                    raise ValueError("ALS certificate changed. Keep the original and review the new job.")
                if item["relation"] == "unlinked":
                    continue  # A plain re-import never undoes a review.
                if prior["relation"] == "unlinked":
                    changes.append(item)
                elif any(prior[k] != item[k] for k in ("sample_id", "relation", "reference")):
                    raise ValueError("Cannot replace a confirmed sample link")
            if changes:
                self._upsert_frame("als_rows", pd.DataFrame(changes), ("batch_id", "kind", "source_row"))
                verify_links(self._table("als_rows"), self._table("samples"))
            return
        if first.source_sha256 in set(saved.source_sha256) or first.source_file in set(saved.source_file):
            raise ValueError("ALS source already registered under another job or filename")
        verify_links(pd.concat([saved, rows], ignore_index=True), self._table("samples"))
        existing = dict(self.con.execute("SELECT method_code, lab_name FROM methods").fetchall())
        for code in sorted(methods):
            if code in existing and not existing[code].upper().startswith("ALS"):
                raise ValueError(f"Method {code} already belongs to a different laboratory")
            if code not in existing:
                self.con.execute("INSERT INTO methods VALUES (?, 'ALS', 'not_stated', 'not_stated', 100, NULL)", [code])
        self.insert_table("als_rows", rows)

    def add_assays(
        self, assays: Iterable[AssayRaw], unmeasured: Iterable[Unmeasured] = (), supersedes: Optional[str] = None,
        *, als_rows: Optional[pd.DataFrame] = None,
    ) -> UpsertResult:
        """
        Store lab results permanently. Loading the same results again changes nothing.

        A batch that is already stored cannot be given different results for the same sample,
        element and method: nothing is loaded and the difference is reported. A corrected
        certificate gets its own batch ID and names the batch it supersedes, so both remain.
        """
        frames = {"assays_raw": self._frame("assays_raw", assays), "unmeasured": self._frame("unmeasured", unmeasured)}
        for name, frame in frames.items():
            if als_rows is None and frame["source_column"].astype(str).str.startswith(PREFIX).any():
                raise ValueError("Use add_als() to keep the ALS row inventory with the certificate")
            if frame["assay_id"].duplicated().any():
                raise ValueError(f"Duplicate keys in the data for '{name}': {frame.loc[frame['assay_id'].duplicated(), 'assay_id'].head(3).tolist()}")
        group, evidence = ["batch_id", "sample_id", "element", "method_code"], ["raw_value", "raw_unit"]
        incoming = pd.concat([f[group + evidence] for f in frames.values()])
        if incoming.empty:
            return UpsertResult()
        batches = incoming["batch_id"].unique().tolist()
        if supersedes is not None:
            known = {x[0] for x in self.con.execute("SELECT batch_id FROM assays_raw UNION SELECT batch_id FROM unmeasured").fetchall()}
            if supersedes not in known:
                raise ValueError(f"Batch '{supersedes}' is not in the database, so it cannot be superseded.")
            if supersedes in batches:
                raise ValueError("A corrected certificate needs its own batch ID, different from the one it supersedes.")
        registered = {r[0] for r in self.con.execute("SELECT DISTINCT batch_id FROM als_rows").fetchall()}
        if als_rows is None and registered.intersection(batches):
            raise ValueError("ALS job IDs cannot be reused for other sources")
        columns = ", ".join(group + evidence)
        stored = self.con.execute(
            f"SELECT {columns} FROM assays_raw WHERE batch_id IN (SELECT unnest($1)) "
            f"UNION ALL SELECT {columns} FROM unmeasured WHERE batch_id IN (SELECT unnest($1))", [batches]
        ).df()

        def readings(frame: pd.DataFrame) -> dict:
            out: dict[tuple, list] = {}
            for *key, value, unit in frame[group + evidence].itertuples(index=False, name=None):
                out.setdefault(tuple(key), []).append((value, unit))
            return {k: sorted(v) for k, v in out.items()}

        if als_rows is not None and len(stored) and not registered.intersection(batches):
            raise ValueError("This job is already in use by a different source")
        old, new = readings(stored), readings(incoming)
        changed = [k for k, v in new.items() if k in old and old[k] != v]
        if changed:
            k = changed[0]
            raise ValueError(
                f"{len(changed)} result(s) differ from what batch '{k[0]}' already holds, e.g. {k[1]} {k[2]}: stored "
                f"{[v for v, _ in old[k]]}, new {[v for v, _ in new[k]]}. Nothing was loaded, because lab evidence is never "
                "overwritten. Load a corrected certificate under its own batch ID with --supersedes."
            )
        total = UpsertResult()
        self.con.execute("BEGIN")
        try:
            if als_rows is not None:
                self._register_als(als_rows, set(incoming.method_code))
            for name, frame in frames.items():
                fresh = frame[[k not in old for k in frame[group].itertuples(index=False, name=None)]]
                if len(fresh):
                    self._upsert_frame(name, fresh, ("assay_id",))
                if name == "assays_raw":
                    total = UpsertResult(new=len(fresh), unchanged=len(frame) - len(fresh))
            if supersedes is not None:
                for batch in batches:
                    self.con.execute("INSERT OR IGNORE INTO batch_links VALUES (?, ?)", [batch, supersedes])
            self.con.execute("COMMIT")
        except Exception:
            self.con.execute("ROLLBACK")
            raise
        return total

    def upsert_methods(self, methods: Iterable[AnalyticalMethod]) -> UpsertResult:
        return self._upsert("methods", methods)

    def upsert_certificates(self, certificates: Iterable[CRMCertificate]) -> UpsertResult:
        return self._upsert("crm_certificates", certificates)

    def upsert_blank_limits(self, limits: Iterable[BlankLimit]) -> UpsertResult:
        return self._upsert("blank_limits", limits)

    # ---------- QA/QC ----------

    def insert_table(self, table: str, frame: pd.DataFrame) -> None:
        """Copy rows from an evidence record into an empty table."""
        columns = [c for c in self._columns(table) if c in frame.columns]
        self.con.register("incoming_rows", frame[columns])
        names = ", ".join(columns)
        self.con.execute(f"INSERT INTO {table} ({names}) SELECT {names} FROM incoming_rows")
        self.con.unregister("incoming_rows")

    def _table(self, name: str) -> pd.DataFrame:
        """A whole table in a fixed order. A database may return rows in any order, and no verdict may depend on it."""
        if name in ("assays_raw", "unmeasured"):
            return self.con.execute(f"""
                SELECT a.* REPLACE (coalesce(r.sample_id, a.sample_id) AS sample_id)
                FROM {name} a LEFT JOIN als_rows r
                ON a.source_sha256 = r.source_sha256 AND a.source_row = r.source_row
                AND a.batch_id = r.batch_id AND starts_with(a.source_column, 'ALS:')
                ORDER BY ALL
            """).df()
        return self.con.execute(f"SELECT * FROM {name} ORDER BY ALL").df()

    def _superseded(self, assays: pd.DataFrame) -> pd.Series:
        """True for results that a corrected certificate reports again, whatever it now says."""
        keys = ["batch_id", "sample_id", "element", "method_code"]
        reported = pd.concat([assays[keys], self._table("unmeasured")[keys]])
        replaced = set()
        for new, old in self.con.execute("SELECT batch_id, supersedes FROM batch_links").fetchall():
            for row in reported[reported["batch_id"] == new].itertuples(index=False, name=None):
                replaced.add((old, *row[1:]))
        return pd.Series([k in replaced for k in assays[keys].itertuples(index=False, name=None)], index=assays.index, dtype=bool)

    def run_qaqc(self, policy: Policy = DEFAULT) -> pd.DataFrame:
        """Judge every CRM, blank and duplicate against a policy and store the results."""
        assays = self._table("assays_raw")
        results = evaluate(
            to_ppm(assays[~self._superseded(assays)]), self._table("samples").astype(object),
            self._table("crm_certificates"), self._table("blank_limits"), policy,
        )
        self.con.execute("DELETE FROM qaqc_results")
        self.add_qaqc(results)
        return self.con.execute("SELECT * FROM qaqc_results ORDER BY batch_id, element, method_code, sample_id, result_id").df()

    def duplicate_pairs(self) -> pd.DataFrame:
        """Every uncensored duplicate with its parent, for grade-dependent precision."""
        assays = self._table("assays_raw")
        return precision.duplicate_pairs(to_ppm(assays[~self._superseded(assays)]), self._table("samples").astype(object))

    def add_qaqc(self, results: Iterable[QAQCBatch]) -> int:
        frame = self._frame("qaqc_results", results)
        if len(frame):
            frame = frame.where(frame.notna(), None)
            self.con.register("incoming_qaqc", frame)
            types = {r[0]: r[1] for r in self.con.execute("DESCRIBE qaqc_results").fetchall()}
            cast = ", ".join(f'CAST("{c}" AS {types[c]})' for c in frame.columns)
            self.con.execute(f"INSERT INTO qaqc_results SELECT {cast} FROM incoming_qaqc")
            self.con.unregister("incoming_qaqc")
        return len(frame)

    # ---------- export ----------

    def decide(
        self, project_id: Optional[str] = None, policy: Policy = DEFAULT, *, exclude_below_dl: bool = False,
        include_qc: bool = False, allow_unranked: bool = False, allow_empty: bool = False,
    ) -> "Decided":
        """
        Apply a policy to the evidence. The evidence is read, never changed.

        Returns the chosen values, the state of every lab result and the reasons for both.
        """
        warnings: list[str] = []
        verify_links(self._table("als_rows"), self._table("samples"))
        qaqc = self.run_qaqc(policy)

        # A fixed order, so that two exports of the same database are identical.
        samples = self.con.execute(
            "SELECT * FROM samples WHERE ($1::VARCHAR IS NULL OR project_id = $1) ORDER BY sample_id", [project_id]
        ).df()
        all_ids = {r[0] for r in self.con.execute("SELECT sample_id FROM samples").fetchall()}
        assays = self._table("assays_raw")
        orphans = sorted(set(assays["sample_id"]) - all_ids)
        if orphans:
            warnings.append(f"{len(orphans)} assayed sample(s) have no metadata and were left out, e.g. {orphans[:3]}")

        is_qc = samples["sample_type"].isin(QC_TYPES)
        controls = set(samples.loc[is_qc, "sample_id"])
        if not include_qc:
            samples = samples[~is_qc]
        scope = assays["sample_id"].isin({*samples["sample_id"], *controls}) | (assays["sample_id"].isin(orphans) & (project_id is None))
        evidence = assays[scope]
        # Every result in scope ends in exactly one state, so nothing disappears silently.
        states = pd.Series("not_preferred", index=evidence.index, dtype=object)
        states[evidence["sample_id"].isin(controls)] = "control"
        states[evidence["sample_id"].isin(orphans)] = "no_sample_metadata"
        superseded = self._superseded(assays)
        old = int((superseded & scope).sum())
        states[superseded[scope]] = "superseded"
        if old:
            warnings.append(f"{old} result(s) were superseded by a corrected certificate. They stay in the record.")
        assays = assays[assays["sample_id"].isin(samples["sample_id"]) & ~superseded].copy()

        # A flat CSV label recurring in other jobs is not evidence of a repeat.
        # Explicit ALS links, declared workbook IDs and programmatic IDs have their own identity contract.
        group = ["sample_id", "element", "method_code"]
        plain = (
            assays.source_file.notna() & ~assays.source_file.astype(str).str.lower().str.endswith(".xlsx")
            & ~assays.source_column.astype(str).str.startswith(PREFIX)
        )
        if plain.any():
            jobs = assays.groupby(group)["batch_id"].transform("nunique")
            ambiguous = (jobs > 1) & plain.groupby([assays[k] for k in group]).transform("any")
            if ambiguous.any():
                ids = sorted(set(assays.loc[ambiguous, "sample_id"]))
                hold = assays.sample_id.isin(ids)
                states.loc[assays.index[hold]] = "identity_review"
                warnings.append(f"Withheld {len(ids)} sample ID(s) recurring across CSV jobs. Verify identity before combining: {ids[:5]}")
                assays = assays.loc[~hold].copy()

        methods = self._table("methods")
        status = batch_status(qaqc, policy)
        verdict = dict(zip(status[STATUS_KEYS].itertuples(index=False, name=None), status["status"]))
        assays["qaqc"] = [
            verdict.get(k, "not_checked")
            for k in zip(assays["batch_id"], assays["element"], assays["method_code"])
        ]
        combos = sorted(set(zip(*(assays[c] for c in STATUS_KEYS))))
        info = {k: r for k, r in zip(status[STATUS_KEYS].itertuples(index=False, name=None), status.itertuples())}
        uncertain = [k for k in combos if verdict.get(k, "not_checked") == "not_checked" or info[k].inconclusive]
        imprecise = [k for k in combos if k in info and info[k].duplicates_to_review]
        rejected = assays["qaqc"] == "failed"
        if policy.failed_batches == "require-pass":
            unproven = {*uncertain, *imprecise}
            rejected |= pd.Series([k in unproven for k in zip(*(assays[c] for c in STATUS_KEYS))], index=assays.index, dtype=bool)
        candidates = assays
        assays, set_aside = apply_qaqc(assays, methods, rejected, drop=policy.failed_batches != "warn")
        states[set_aside.index] = set_aside
        removed = {
            k: int((set_aside == code).sum())
            for k, code in (("replaced", "replaced_by_reassay"), ("excluded", "batch_rejected"), ("withheld", "follow_up_withheld"))
        }
        names = self._names([k for k in combos if verdict.get(k) == "failed"])
        what = "failed or unproven QA/QC" if policy.failed_batches == "require-pass" else "failed QA/QC"
        kept = int((assays["qaqc"] == "failed").sum())
        if removed["replaced"]:
            warnings.append(f"{removed['replaced']} assay(s) from {what} were replaced by a re-assay: {names}")
        if kept:
            warnings.append(f"{kept} assay(s) from {what} were kept: {names}")
        if removed["excluded"]:
            warnings.append(f"{removed['excluded']} assay(s) from {what} were left out: {names}")
        if removed["withheld"]:
            warnings.append(
                f"{removed['withheld']} follow-up assay(s) were withheld because the preferred method was rejected "
                "for those samples. Follow-ups cover selected grades, so keeping them alone would bias the data."
            )
        warnings += self._partial_reassays(candidates, assays, rejected)
        if uncertain:
            warnings.append(
                f"{len(uncertain)} batch/element/method combination(s) have no usable QA/QC pass or an "
                f"inconclusive control: {self._names(uncertain)}"
            )
        if imprecise:
            verb = "were left out" if policy.failed_batches == "require-pass" else "were kept"
            warnings.append(
                f"Duplicates failed in {len(imprecise)} batch/element/method combination(s) without failing the "
                f"batch. Their assays {verb}. Review sampling precision: {self._names(imprecise)}"
            )

        drifting = qaqc[qaqc["warn_flag"].eq(True).fillna(False).astype(bool)]
        if len(drifting):
            names = sorted({f"{b}/{e}" for b, e in zip(drifting["batch_id"], drifting["element"])})
            warnings.append(f"{len(drifting)} CRM result(s) passed but lie beyond 2 SD: {names[:6]}")

        loose = qaqc[qaqc["pass_flag"].isna() & (qaqc["qaqc_type"] == "blank") & (qaqc["measured_val"] > 0)]
        if len(loose):
            names = sorted({f"{b}/{e}" for b, e in zip(loose["batch_id"], loose["element"])})
            warnings.append(f"{len(loose)} blank result(s) could not be judged. Load blank limits for {names[:6]}")

        decisions = resolve(assays, methods, allow_unranked=allow_unranked, policy=policy)
        by_id = pd.Series(evidence.index, index=evidence["assay_id"])

        def mark(chosen: pd.DataFrame, state: str) -> None:
            for ids in chosen["result_ids"]:
                states[by_id[ids.split(RESULT_SEPARATOR)]] = state

        mark(decisions, "used")
        if exclude_below_dl:
            mark(decisions[decisions["qualifier"] == "<"], "below_detection_excluded")
            decisions = decisions[decisions["qualifier"] != "<"]
        if decisions.empty and not allow_empty:
            raise ValueError("Nothing to export: no assays match the selected samples and options. " + " ".join(warnings[:3]))

        conflict_mask = decisions["reason"].astype(str).str.contains("CONFLICT")
        judged = decisions.assign(included_in_features=~conflict_mask if policy.conflicts == "exclude" else True)
        if conflict_mask.any():
            action = "excluded" if policy.conflicts == "exclude" else "retained for diagnostic review"
            warnings.append(f"{int(conflict_mask.sum())} value(s) have contradictory results and were {action}. Search the decisions file for CONFLICT.")
        if policy.conflicts == "exclude":
            mark(decisions[conflict_mask], "conflict")
            decisions = decisions[~conflict_mask]
        shift = {}
        if len(assays) < len(candidates) or len(decisions) < len(judged):
            before = resolve(candidates, methods, allow_unranked=True, policy=policy)
            if exclude_below_dl:
                before = before[before["qualifier"] != "<"]
            shift = self._grade_shift(before, decisions)
        moved = [
            f"{e} mean {s['mean_before']:.4g} to {s['mean_after']:.4g} ppm, median {s['median_before']:.4g} to {s['median_after']:.4g} ppm"
            for e, s in shift.items() if s["warn"]
        ]
        if moved:
            warnings.append(f"Exclusions changed the grade distribution, so the remaining samples may not represent the area: {'; '.join(moved)}")
        over = decisions[decisions["qualifier"] == ">"]
        if len(over):
            warnings.append(
                f"{len(over)} value(s) are still over-range minimums, not measurements: "
                f"{over['element'].value_counts().to_dict()}"
            )
        total = methods.set_index("method_code")["is_near_total"]
        kinds = decisions.assign(total=decisions["method_code"].map(total)).dropna(subset=["total"])
        mixed = kinds.groupby("element")["total"].nunique()
        if (mixed > 1).any():
            warnings.append(f"Partial and near-total digests are mixed across samples for {sorted(mixed.index[mixed > 1])}")

        scanner = set(methods.loc[methods["instrument"] == InstrumentType.PXRF.value, "method_code"])
        scanned = decisions[decisions["method_code"].isin(scanner)]
        if len(scanned):
            warnings.append(
                f"{len(scanned)} value(s) come only from a portable XRF, with no laboratory result: "
                f"{scanned['element'].value_counts().sort_index().to_dict()}. Do not mix them with laboratory grades unexamined."
            )
        blanks = self._table("unmeasured")
        flags = screen(to_ppm(evidence), blanks[blanks["sample_id"].isin(samples["sample_id"])], policy)
        for flag, n in flags["flag"].value_counts().sort_index().items():
            warnings.append(f"{n} result(s) flagged {flag}. Nothing was removed. See the flags table.")
        summary = {
            "flags": {k: int(n) for k, n in flags["flag"].value_counts().sort_index().items()},
            "failed_qaqc_policy": policy.failed_batches,
            "conflict_policy": policy.conflicts,
            "policy": policy.record(),
            "result_states": {k: int(n) for k, n in states.value_counts().sort_index().items()},
            "assays_removed_by_qaqc": removed,
            "unverified_qaqc_combinations": ["/".join(k) for k in uncertain],
            "failed_duplicate_combinations": ["/".join(k) for k in imprecise],
            "conflicting_values": int(conflict_mask.sum()),
            "grade_shift": shift,
            "failed_batches": status[status["status"] == "failed"].drop(columns="status").to_dict("records"),
            "value_status": {
                e: {s: int(n) for s, n in g["qaqc"].value_counts().items()} for e, g in decisions.groupby("element")
            },
            "qaqc": {
                "passed": int(qaqc["pass_flag"].eq(True).sum()),
                "failed": int(qaqc["pass_flag"].eq(False).sum()),
                "not_judged": int(qaqc["pass_flag"].isna().sum()),
                "crm_beyond_2sd": int(qaqc["warn_flag"].eq(True).sum()),
            },
        }
        return Decided(samples, evidence, decisions, judged, states, qaqc, flags, summary, warnings)

    def export_ml_geoparquet(
        self,
        output_path: str | Path,
        project_id: Optional[str] = None,
        exclude_below_dl: bool = False,
        include_qc: bool = False,
        failed_qaqc: Optional[Literal["warn", "exclude", "require-pass"]] = None,
        allow_unranked: bool = False,
        conflicts: Optional[Literal["warn", "exclude"]] = None,
        policy: Policy = DEFAULT,
    ) -> ExportResult:
        """
        Write one row per sample with '<element>_ppm', qualifier, limit, QC, method, batch and result IDs,
        plus a decisions file that explains every chosen value and a JSON audit.

        failed_qaqc and conflicts change those two rules of the policy for this export only.
        """
        policy = policy.with_changes(failed_batches=failed_qaqc, conflicts=conflicts)
        out = Path(output_path)
        decided = self.decide(
            project_id, policy, exclude_below_dl=exclude_below_dl, include_qc=include_qc, allow_unranked=allow_unranked
        )
        samples, decisions, evidence, warnings = decided.samples, decided.decisions, decided.judged, decided.warnings
        if decisions.empty:
            # Keep the evidence even when nothing is safe to export.
            out.parent.mkdir(parents=True, exist_ok=True)
            path = out.with_suffix(".conflicts.csv")
            evidence.to_csv(path, index=False)
            raise ValueError(f"Nothing to export after excluding contradictory values; inspect {path.name}. Existing feature files were not changed.")

        method_counts = decisions.groupby("element")["method_code"].nunique()
        mixed = method_counts[method_counts > 1].index.tolist()
        if mixed:
            warnings.append(
                f"Multiple analytical methods selected for {', '.join(mixed)}. "
                "Use the *_ppm_method columns to separate methods before modelling."
            )
        wide = self._widen(decisions)
        table = samples.set_index("sample_id").join(wide, how="inner").reset_index()
        no_assays = len(samples) - len(table)
        if no_assays:
            warnings.append(f"{no_assays} sample(s) have no assays and were left out.")
        table["cv_group"] = self._validation_group(table)  # before intervals move off the collar
        surveys = self._table("surveys")
        table, unsurveyed = place_intervals(table, surveys)
        if unsurveyed:
            warnings.append(f"{len(unsurveyed)} hole(s) have no downhole survey and were treated as vertical, e.g. {unsurveyed[:3]}")
        self._add_solubility(table, warnings)
        table = table.drop(columns=["crm_id", "parent_sample_id"]) if not include_qc else table
        gdf = gpd.GeoDataFrame(
            table.drop(columns=["latitude", "longitude"]),
            geometry=gpd.points_from_xy(table["longitude"], table["latitude"]),
            crs="EPSG:4326",
        )
        located = table["longitude"].notna().to_numpy()
        order = np.full(len(gdf), np.iinfo(np.int64).max)
        if located.any():
            order[located] = gdf[located].hilbert_distance().to_numpy()
        gdf = gdf.iloc[np.argsort(order, kind="stable")].reset_index(drop=True)

        out.parent.mkdir(parents=True, exist_ok=True)
        gdf.to_parquet(out, write_covering_bbox=True)
        decisions_path = out.with_suffix(".decisions.csv")
        evidence.to_csv(decisions_path, index=False)
        audit = {
            "samples": len(gdf),
            "project": project_id,
            **decided.summary,
            "coverage": {e: int(n) for e, n in decisions["element"].value_counts().sort_index().items()},
            "methods_used": {
                e: {m: int(n) for m, n in g["method_code"].value_counts().items()}
                for e, g in decisions.groupby("element")
            },
            "warnings": warnings,
        }
        if len(decided.flags):
            decided.flags.to_csv(out.with_suffix(".flags.csv"), index=False)
        audit_path = out.with_suffix(".audit.json")
        audit_path.write_text(json.dumps(audit, indent=2), encoding="utf-8")
        return ExportResult(out, decisions_path, audit_path, audit, warnings)

    @staticmethod
    def _grade_shift(before: pd.DataFrame, after: pd.DataFrame) -> dict[str, dict]:
        """Mean and median grade per element with and without the excluded values."""
        out = {}
        kept = {e: g["value_ppm"] for e, g in after.groupby("element")}
        for element, group in before.groupby("element"):
            if element not in kept:
                continue  # coverage already shows that nothing is left
            row = {}
            for stat in ("mean", "median"):
                row[f"{stat}_before"] = float(group["value_ppm"].agg(stat))
                row[f"{stat}_after"] = float(kept[element].agg(stat))
            row["warn"] = any(
                abs(row[f"{s}_after"] - row[f"{s}_before"]) > GRADE_SHIFT_WARNING * row[f"{s}_before"]
                for s in ("mean", "median")
            )
            out[element] = row
        return out

    @staticmethod
    def _names(combinations: list[tuple], most: int = 6) -> list[str]:
        return ["/".join(k) for k in combinations[:most]]

    @staticmethod
    def _partial_reassays(before: pd.DataFrame, after: pd.DataFrame, rejected: pd.Series) -> list[str]:
        """Warn when excluding a failed batch leaves some of its samples with a value and others without."""
        keys = ["sample_id", "element"]
        failed = before[rejected]
        if failed.empty or failed.index.isin(after.index).any():
            return []  # nothing was rejected, or rejected values are still present
        have = set(after[keys].itertuples(index=False, name=None))
        out = []
        for (batch, element), g in failed.groupby(["batch_id", "element"]):
            n = sum((s, element) in have for s in g["sample_id"].unique())
            if 0 < n < g["sample_id"].nunique():
                out.append(
                    f"Only {n} of {g['sample_id'].nunique()} samples in rejected batch {batch}/{element} still have a value. "
                    "If the re-assayed samples were chosen by grade, the remaining values are biased."
                )
        return out

    @staticmethod
    def _add_solubility(table: pd.DataFrame, warnings: list[str]) -> None:
        """Acid-soluble over total metal, near 1 in oxide ore and near 0 in sulphide ore."""
        for soluble, total in ACID_SOLUBLE.items():
            s, t = f"{soluble}_ppm", f"{total}_ppm"
            if s not in table or t not in table:
                continue
            measured = table[f"{s}_qual"].eq("=") & table[f"{t}_qual"].eq("=") & (table[t] > 0)
            ratio = (table[s] / table[t]).where(measured)
            table[f"{total}_acid_soluble_ratio"] = ratio
            over = int((ratio > MAX_SOLUBLE_RATIO).sum())
            if over:
                warnings.append(f"{over} sample(s) have more acid-soluble than total {total}, which is impossible. Check the certificates.")

    @staticmethod
    def _widen(decisions: pd.DataFrame) -> pd.DataFrame:
        fields = {
            "value_ppm": "_ppm", "qualifier": "_ppm_qual", "dl_ppm": "_ppm_dl", "qaqc": "_ppm_qaqc",
            "method_code": "_ppm_method", "batch_id": "_ppm_batch", "result_ids": "_ppm_result_ids",
        }
        return pd.concat([
            decisions.pivot(index="sample_id", columns="element", values=source).sort_index(axis=1).add_suffix(suffix)
            for source, suffix in fields.items()
        ], axis=1)

    @staticmethod
    def _validation_group(table: pd.DataFrame) -> pd.Series:
        """Hole ID for drilling, otherwise a grid cell. Keep each group on one side of a split."""
        cell = (
            "cell_" + np.floor(table["latitude"].astype(float) / GRID_DEGREES).astype("Int64").astype(str)
            + "_" + np.floor(table["longitude"] / GRID_DEGREES).astype("Int64").astype(str)
        )
        return table["hole_id"].where(table["hole_id"].notna(), cell)

    def trace(self, sample_id: str, element: Optional[str] = None) -> pd.DataFrame:
        """Every stored lab result for a sample, exactly as reported."""
        return self.con.execute(
            """
            SELECT a.element, a.raw_value, a.raw_unit, a.numeric_value, a.unit, a.method_code,
                   m.rank_priority, a.batch_id, a.repeat_no
            FROM assays_raw a LEFT JOIN methods m USING (method_code)
            LEFT JOIN als_rows r ON a.source_sha256 = r.source_sha256 AND a.source_row = r.source_row
                AND a.batch_id = r.batch_id AND starts_with(a.source_column, 'ALS:')
            WHERE (a.sample_id = $1 OR r.sample_id = $1) AND ($2::VARCHAR IS NULL OR a.element = $2)
            ORDER BY a.element, m.rank_priority NULLS LAST, a.method_code, a.batch_id, a.repeat_no
            """,
            [sample_id, element],
        ).df()

    def close(self) -> None:
        self.con.close()

    def __enter__(self) -> "GeochemStore":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()
