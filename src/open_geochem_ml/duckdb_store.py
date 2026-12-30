import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Literal, Optional

import duckdb
import geopandas as gpd
import numpy as np
import pandas as pd
from pydantic import BaseModel

from open_geochem_ml import precision
from open_geochem_ml.assay_long import AssayRaw
from open_geochem_ml.checks import evaluate
from open_geochem_ml.methods import AnalyticalMethod
from open_geochem_ml.qaqc import BlankLimit, CRMCertificate, QAQCBatch, QAQCType
from open_geochem_ml.resolve import resolve, to_ppm
from open_geochem_ml.sample_metadata import QC_SAMPLE_TYPES, Sample

SCHEMA_VERSION = 2
QC_TYPES = {t.value for t in QC_SAMPLE_TYPES}
# A failed standard or blank points at the laboratory batch. A failed duplicate may only reflect
# uneven mineralization in the ground, so it is reported without discarding the batch.
BATCH_CONTROLS = {QAQCType.CRM.value, QAQCType.BLANK.value}
GRADE_SHIFT_WARNING = 0.10  # relative change in mean or median grade caused by exclusions
GRID_DEGREES = 0.01  # about 1.1 km, used to group surface samples for validation

# table -> (model, primary key columns)
TABLES: dict[str, tuple[type[BaseModel], tuple[str, ...]]] = {
    "samples": (Sample, ("sample_id",)),
    "methods": (AnalyticalMethod, ("method_code",)),
    "assays_raw": (AssayRaw, ("assay_id",)),
    "crm_certificates": (CRMCertificate, ("crm_id", "element", "method_code")),
    "blank_limits": (BlankLimit, ("element", "method_code")),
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
        rank_priority INTEGER NOT NULL, is_near_total BOOLEAN NOT NULL
    );
    CREATE TABLE IF NOT EXISTS assays_raw (
        assay_id VARCHAR PRIMARY KEY, sample_id VARCHAR NOT NULL, batch_id VARCHAR NOT NULL,
        method_code VARCHAR NOT NULL, element VARCHAR NOT NULL,
        raw_value VARCHAR NOT NULL, raw_unit VARCHAR NOT NULL,
        numeric_value DOUBLE NOT NULL, qualifier VARCHAR NOT NULL, unit VARCHAR NOT NULL,
        repeat_no INTEGER NOT NULL, lower_dl DOUBLE, upper_dl DOUBLE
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
    CREATE TABLE IF NOT EXISTS qaqc_results (
        batch_id VARCHAR NOT NULL, lab_job_id VARCHAR NOT NULL, qaqc_type VARCHAR NOT NULL,
        element VARCHAR NOT NULL, method_code VARCHAR, sample_id VARCHAR, crm_id VARCHAR,
        expected_val DOUBLE NOT NULL, expected_sd DOUBLE, measured_val DOUBLE NOT NULL,
        lower_dl DOUBLE, tolerance DOUBLE, z_score DOUBLE, pass_flag BOOLEAN, warn_flag BOOLEAN,
        analyzed_date DATE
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
        # QA/QC results are rebuilt on every run, so older databases only need the new column.
        self.con.execute("ALTER TABLE qaqc_results ADD COLUMN IF NOT EXISTS warn_flag BOOLEAN")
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
        if frame.empty:
            return UpsertResult()
        keys = TABLES[table][1]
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
        if table == "samples":
            collision = self.con.execute(
                "SELECT t.sample_id, t.project_id, i.project_id FROM samples t JOIN incoming i "
                "USING (sample_id) WHERE t.project_id IS DISTINCT FROM i.project_id LIMIT 3"
            ).fetchall()
            if collision:
                raise ValueError(
                    f"Sample IDs already belong to another project: {collision}. "
                    "Use globally unique, project-prefixed sample and parent IDs in metadata and assay files."
                )
        matched, changed = self.con.execute(
            f"SELECT count(*), count(*) FILTER (WHERE {differs}) FROM incoming i JOIN {table} t ON {on}"
        ).fetchone()
        self.con.execute(f"INSERT OR REPLACE INTO {table} BY NAME SELECT * FROM incoming")
        return UpsertResult(len(frame) - matched, changed, matched - changed)

    def upsert_samples(self, samples: Iterable[Sample]) -> UpsertResult:
        return self._upsert("samples", samples)

    def upsert_assays(self, assays: Iterable[AssayRaw]) -> UpsertResult:
        return self._upsert("assays_raw", assays)

    def upsert_methods(self, methods: Iterable[AnalyticalMethod]) -> UpsertResult:
        return self._upsert("methods", methods)

    def upsert_certificates(self, certificates: Iterable[CRMCertificate]) -> UpsertResult:
        return self._upsert("crm_certificates", certificates)

    def upsert_blank_limits(self, limits: Iterable[BlankLimit]) -> UpsertResult:
        return self._upsert("blank_limits", limits)

    # ---------- QA/QC ----------

    def run_qaqc(self) -> pd.DataFrame:
        """Re-judge every CRM, blank and duplicate in the database and store the results."""
        results = evaluate(
            to_ppm(self.con.execute("SELECT * FROM assays_raw").df()),
            self.con.execute("SELECT * FROM samples").df().astype(object),
            self.con.execute("SELECT * FROM crm_certificates").df(),
            self.con.execute("SELECT * FROM blank_limits").df(),
        )
        self.con.execute("DELETE FROM qaqc_results")
        self.add_qaqc(results)
        return self.con.execute("SELECT * FROM qaqc_results ORDER BY batch_id, element").df()

    def duplicate_pairs(self) -> pd.DataFrame:
        """Every uncensored duplicate with its parent, for grade-dependent precision."""
        return precision.duplicate_pairs(
            to_ppm(self.con.execute("SELECT * FROM assays_raw").df()),
            self.con.execute("SELECT * FROM samples").df().astype(object),
        )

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

    def export_ml_geoparquet(
        self,
        output_path: str | Path,
        project_id: Optional[str] = None,
        exclude_below_dl: bool = False,
        include_qc: bool = False,
        failed_qaqc: Literal["warn", "exclude", "require-pass"] = "exclude",
        allow_unranked: bool = False,
        conflicts: Literal["warn", "exclude"] = "exclude",
    ) -> ExportResult:
        """
        Write one row per sample with '<element>_ppm', its qualifier and its detection limit,
        plus a decisions file that explains every chosen value and a JSON audit.
        """
        if failed_qaqc not in ("warn", "exclude", "require-pass"):
            raise ValueError("failed_qaqc must be 'warn', 'exclude' or 'require-pass'.")
        if conflicts not in ("warn", "exclude"):
            raise ValueError("conflicts must be 'warn' or 'exclude'.")
        out = Path(output_path)
        warnings: list[str] = []
        qaqc = self.run_qaqc()

        samples = self.con.execute(
            "SELECT * FROM samples WHERE ($1::VARCHAR IS NULL OR project_id = $1)", [project_id]
        ).df()
        all_ids = {r[0] for r in self.con.execute("SELECT sample_id FROM samples").fetchall()}
        assays = self.con.execute("SELECT * FROM assays_raw").df()
        orphans = sorted(set(assays["sample_id"]) - all_ids)
        if orphans:
            warnings.append(f"{len(orphans)} assayed sample(s) have no metadata and were left out, e.g. {orphans[:3]}")

        is_qc = samples["sample_type"].isin(QC_TYPES)
        if not include_qc:
            samples = samples[~is_qc]
        assays = assays[assays["sample_id"].isin(samples["sample_id"])]

        failed = qaqc[qaqc["pass_flag"].eq(False)]
        blocking = failed["qaqc_type"].isin(BATCH_CONTROLS)
        batch_failures = failed[blocking]
        hit = set(zip(batch_failures["batch_id"], batch_failures["element"], batch_failures["method_code"]))
        bad = pd.Series(
            [k in hit for k in zip(assays["batch_id"], assays["element"], assays["method_code"])],
            index=assays.index, dtype=bool,
        )
        keys = list(zip(assays["batch_id"], assays["element"], assays["method_code"]))
        passed = qaqc[qaqc["pass_flag"].eq(True)]
        good = set(zip(passed["batch_id"], passed["element"], passed["method_code"]))
        unknown = qaqc[qaqc["pass_flag"].isna()]
        inconclusive = set(zip(unknown["batch_id"], unknown["element"], unknown["method_code"]))
        unverified = set(keys) - good - hit
        uncertain = unverified | (set(keys) & inconclusive)
        if bad.any():
            verb = "were kept" if failed_qaqc == "warn" else "were left out"
            pairs = sorted({f"{b}/{e}/{m}" for b, e, m in set(keys) & hit})
            warnings.append(f"{int(bad.sum())} assay(s) from failed QA/QC {verb}: {pairs[:6]}")
        if uncertain:
            pairs = sorted(f"{b}/{e}/{m}" for b, e, m in uncertain)
            warnings.append(f"{len(uncertain)} batch/element/method combination(s) have no usable QA/QC pass or an inconclusive control: {pairs[:5]}")
        poor = failed[~blocking]
        imprecise = set(keys) & set(zip(poor["batch_id"], poor["element"], poor["method_code"]))
        if imprecise:
            verb = "were left out" if failed_qaqc == "require-pass" else "were kept"
            pairs = sorted(f"{b}/{e}/{m}" for b, e, m in imprecise)
            warnings.append(f"Duplicates failed in {len(imprecise)} batch/element/method combination(s), whose assays {verb}. Review sampling precision: {pairs[:5]}")
        rejected = bad if failed_qaqc != "warn" else pd.Series(False, index=assays.index)
        if failed_qaqc == "require-pass":
            rejected = rejected | pd.Series([k in uncertain or k in imprecise for k in keys], index=assays.index, dtype=bool)
        candidates = assays
        assays = assays[~rejected]

        drifting = qaqc[qaqc["warn_flag"].eq(True).fillna(False).astype(bool)]
        if len(drifting):
            names = sorted({f"{b}/{e}" for b, e in zip(drifting["batch_id"], drifting["element"])})
            warnings.append(f"{len(drifting)} CRM result(s) passed but lie beyond 2 SD: {names[:6]}")

        loose = qaqc[qaqc["pass_flag"].isna() & (qaqc["qaqc_type"] == "blank") & (qaqc["measured_val"] > 0)]
        if len(loose):
            names = sorted({f"{b}/{e}" for b, e in zip(loose["batch_id"], loose["element"])})
            warnings.append(f"{len(loose)} blank result(s) could not be judged. Load blank limits for {names[:6]}")

        methods = self.con.execute("SELECT * FROM methods").df()
        decisions = resolve(assays, methods, allow_unranked=allow_unranked)
        if exclude_below_dl:
            decisions = decisions[decisions["qualifier"] != "<"]
        if decisions.empty:
            raise ValueError("Nothing to export: no assays match the selected samples and options.")

        conflict_mask = decisions["reason"].str.contains("CONFLICT")
        audit_decisions = decisions.copy()
        audit_decisions["included_in_features"] = ~conflict_mask if conflicts == "exclude" else True
        if conflict_mask.any():
            action = "excluded" if conflicts == "exclude" else "retained for diagnostic review"
            warnings.append(f"{int(conflict_mask.sum())} value(s) have contradictory results and were {action}. Search the decisions file for CONFLICT.")
        if conflicts == "exclude":
            decisions = decisions[~conflict_mask]
        if decisions.empty:
            # Preserve the decision evidence even when no numerical feature is safe to export.
            out.parent.mkdir(parents=True, exist_ok=True)
            path = out.with_suffix(".conflicts.csv")
            audit_decisions.to_csv(path, index=False)
            raise ValueError(f"Nothing to export after excluding contradictory values; inspect {path.name}. Existing feature files were not changed.")
        shift = {}
        if rejected.any() or conflict_mask.any():
            before = resolve(candidates, methods, allow_unranked=True)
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

        wide = self._widen(decisions)
        table = samples.set_index("sample_id").join(wide, how="inner").reset_index()
        no_assays = len(samples) - len(table)
        if no_assays:
            warnings.append(f"{no_assays} sample(s) have no assays and were left out.")
        table["cv_group"] = self._validation_group(table)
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
        audit_decisions.to_csv(decisions_path, index=False)
        audit = {
            "samples": len(gdf),
            "project": project_id,
            "failed_qaqc_policy": failed_qaqc,
            "conflict_policy": conflicts,
            "assays_excluded_by_qaqc": int(rejected.sum()),
            "unverified_qaqc_combinations": sorted(f"{b}/{e}/{m}" for b, e, m in uncertain),
            "conflicting_values": int(conflict_mask.sum()),
            "failed_duplicate_combinations": sorted(f"{b}/{e}/{m}" for b, e, m in imprecise),
            "grade_shift": shift,
            "qaqc": {
                "passed": int(qaqc["pass_flag"].eq(True).sum()),
                "failed": int(qaqc["pass_flag"].eq(False).sum()),
                "not_judged": int(qaqc["pass_flag"].isna().sum()),
                "crm_beyond_2sd": int(qaqc["warn_flag"].eq(True).sum()),
            },
            "coverage": {e: int(n) for e, n in decisions["element"].value_counts().sort_index().items()},
            "methods_used": {
                e: {m: int(n) for m, n in g["method_code"].value_counts().items()}
                for e, g in decisions.groupby("element")
            },
            "warnings": warnings,
        }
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
    def _widen(decisions: pd.DataFrame) -> pd.DataFrame:
        parts = []
        for source, suffix in (("value_ppm", "_ppm"), ("qualifier", "_ppm_qual"), ("dl_ppm", "_ppm_dl")):
            part = decisions.pivot(index="sample_id", columns="element", values=source)
            parts.append(part.add_suffix(suffix))
        wide = pd.concat(parts, axis=1)
        elements = sorted(decisions["element"].unique())
        return wide[[e + s for s in ("_ppm", "_ppm_qual", "_ppm_dl") for e in elements]]

    @staticmethod
    def _validation_group(table: pd.DataFrame) -> pd.Series:
        """Hole ID for drilling, otherwise a grid cell. Keep each group on one side of a split."""
        cell = (
            "cell_" + np.floor(table["latitude"] / GRID_DEGREES).astype("Int64").astype(str)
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
            WHERE a.sample_id = $1 AND ($2::VARCHAR IS NULL OR a.element = $2)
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
