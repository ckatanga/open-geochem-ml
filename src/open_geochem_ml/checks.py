"""Judge the QC samples that sit inside each lab batch, then the batch itself."""

import pandas as pd

from open_geochem_ml.qaqc import MIN_DUPLICATE_PAIRS, REQUIRED_SHARE, QAQCBatch, QAQCType
from open_geochem_ml.sample_metadata import SampleType

DUPLICATE_KIND = {
    SampleType.DUPLICATE.value: QAQCType.FIELD_DUPLICATE,
    SampleType.PULP_DUPLICATE.value: QAQCType.PULP_DUPLICATE,
}


def evaluate(
    assays: pd.DataFrame, samples: pd.DataFrame, certificates: pd.DataFrame, blank_limits: pd.DataFrame
) -> list[QAQCBatch]:
    """
    Build QA/QC results from assays on CRM, blank and duplicate samples. Assays need value_ppm.
    Blanks use the loaded limit, or a multiple of the lowest '<' value seen for that method.
    Duplicates use that same detection limit, when there is one, to relax the limit near it.
    Results that cannot be judged keep pass_flag None, so gaps stay visible.
    """
    info = samples.set_index("sample_id")
    data = assays[assays["sample_id"].isin(info.index)]
    kind = data["sample_id"].map(info["sample_type"])
    # Best evidence of a detection limit: the lowest '<' value for that method and element.
    limits = assays[assays["qualifier"] == "<"].groupby(["method_code", "element"])["value_ppm"].min()
    certs = {(c.crm_id, c.element, c.method_code or ""): c for c in certificates.itertuples()}
    ceilings = {(b.element, b.method_code or ""): b.max_ppm for b in blank_limits.itertuples()}
    originals = data[data["repeat_no"] == 1].set_index(["sample_id", "element", "method_code"])
    originals = originals[~originals.index.duplicated()]

    out: list[QAQCBatch] = []
    for a in data[kind.isin([SampleType.CRM.value, SampleType.BLANK.value, *DUPLICATE_KIND])].itertuples():
        sample_type = info.at[a.sample_id, "sample_type"]
        common = dict(
            batch_id=a.batch_id, lab_job_id=a.batch_id, element=a.element,
            method_code=a.method_code, sample_id=a.sample_id, measured_val=a.value_ppm,
        )
        if sample_type == SampleType.CRM.value:
            crm = info.at[a.sample_id, "crm_id"]
            cert = certs.get((crm, a.element, a.method_code)) or certs.get((crm, a.element, ""))
            if cert is None:
                continue  # the standard is not certified for this element
            result = QAQCBatch(
                qaqc_type=QAQCType.CRM, crm_id=crm, expected_val=cert.certified_ppm,
                expected_sd=cert.sd_ppm, **common,
            )
            if a.qualifier != "=":
                # A censored result only fails if its limit already rules the certified value out.
                wrong = cert.certified_ppm > a.value_ppm if a.qualifier == "<" else cert.certified_ppm < a.value_ppm
                result.z_score, result.pass_flag = None, False if wrong else None
                result.warn_flag = None
        elif sample_type == SampleType.BLANK.value:
            dl = limits.get((a.method_code, a.element))
            cap = ceilings.get((a.element, a.method_code)) or ceilings.get((a.element, ""))
            result = QAQCBatch(
                qaqc_type=QAQCType.BLANK, expected_val=0.0, lower_dl=dl, tolerance=cap, **common
            )
            if a.qualifier == "<":
                result.pass_flag = True
        else:
            key = (info.at[a.sample_id, "parent_sample_id"], a.element, a.method_code)
            if key not in originals.index:
                continue
            parent = originals.loc[key]
            result = QAQCBatch(
                qaqc_type=DUPLICATE_KIND[sample_type], expected_val=parent["value_ppm"],
                lower_dl=limits.get((a.method_code, a.element)), **common,
            )
            if a.qualifier != "=" or parent["qualifier"] != "=":
                same = a.qualifier == parent["qualifier"] and a.value_ppm == parent["value_ppm"]
                result.pass_flag = True if same else None
        out.append(result)
    return out


STATUS_KEYS = ["batch_id", "element", "method_code"]
DUPLICATE_TYPES = [kind.value for kind in DUPLICATE_KIND.values()]


def batch_status(qaqc: pd.DataFrame) -> pd.DataFrame:
    """
    One verdict per batch, element and method: 'passed', 'failed' or 'not_checked'.

    A failed standard or blank fails the batch. Duplicates fail it only as a set: at least
    MIN_DUPLICATE_PAIRS judged pairs of one type, with fewer than REQUIRED_SHARE passing.
    The same rule is used by the precision report. Failed pairs in smaller sets are counted in
    'duplicates_to_review', because a handful of pairs cannot show that a batch is imprecise.
    """
    rows = []
    for key, group in qaqc.groupby(STATUS_KEYS, sort=True):
        judged = group[group["pass_flag"].notna()]
        is_dup = judged["qaqc_type"].isin(DUPLICATE_TYPES)
        reasons = [
            f"{kind} failed" for kind in ("crm", "blank")
            if (judged.loc[judged["qaqc_type"] == kind, "pass_flag"].eq(False)).any()
        ]
        review = 0
        for kind, pairs in judged[is_dup].groupby("qaqc_type"):
            share = float(pairs["pass_flag"].astype(bool).mean())
            if len(pairs) >= MIN_DUPLICATE_PAIRS and share < REQUIRED_SHARE:
                reasons.append(f"{share:.0%} of {len(pairs)} {kind} pairs within limits")
            else:
                review += int(pairs["pass_flag"].eq(False).sum())
        status = "failed" if reasons else ("passed" if len(judged) else "not_checked")
        rows.append([*key, status, "; ".join(reasons), review])
    return pd.DataFrame(rows, columns=[*STATUS_KEYS, "status", "reason", "duplicates_to_review"])
