"""Judge the QC samples that sit inside each lab batch, then the batch itself."""

import pandas as pd

from open_geochem_ml.core.samples import SampleType
from open_geochem_ml.policies.policy import DEFAULT, Policy
from open_geochem_ml.policies.qaqc import QAQCBatch, QAQCType

DUPLICATE_KIND = {
    SampleType.DUPLICATE.value: QAQCType.FIELD_DUPLICATE,
    SampleType.PULP_DUPLICATE.value: QAQCType.PULP_DUPLICATE,
}


def evaluate(
    assays: pd.DataFrame, samples: pd.DataFrame, certificates: pd.DataFrame, blank_limits: pd.DataFrame,
    policy: Policy = DEFAULT,
) -> list[QAQCBatch]:
    """
    Build QA/QC results from assays on CRM, blank and duplicate samples. Assays need value_ppm.
    Blanks use the loaded limit, or a multiple of the observed detection limit: the lowest '<' value
    in the same batch, method and element, or in any batch of that method when the batch has none.
    A '<' blank needs a loaded limit to pass, because its own detection limit proves nothing.
    Duplicates use that same detection limit, when there is one, to relax the limit near it.
    Results that cannot be judged keep pass_flag None, so gaps stay visible.
    """
    info = samples.set_index("sample_id")
    data = assays[assays["sample_id"].isin(info.index)]
    kind = data["sample_id"].map(info["sample_type"])
    # Best evidence of a detection limit: the lowest '<' value for that batch, method and element.
    censored = assays[assays["qualifier"] == "<"]
    limits = censored.groupby(["batch_id", "method_code", "element"])["value_ppm"].min()
    method_limits = censored.groupby(["method_code", "element"])["value_ppm"].min()

    def detection_limit(a) -> float | None:
        own = limits.get((a.batch_id, a.method_code, a.element))
        return own if own is not None else method_limits.get((a.method_code, a.element))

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
            result_id=getattr(a, "assay_id", None), warning_z=policy.crm_warning_z, dl_allowance=policy.duplicate_dl_allowance,
        )
        if sample_type == SampleType.CRM.value:
            crm = info.at[a.sample_id, "crm_id"]
            cert = certs.get((crm, a.element, a.method_code)) or certs.get((crm, a.element, ""))
            if cert is None:
                continue  # the standard is not certified for this element
            result = QAQCBatch(
                qaqc_type=QAQCType.CRM, crm_id=crm, expected_val=cert.certified_ppm,
                expected_sd=cert.sd_ppm, tolerance=policy.crm_max_z, **common,
            )
            if a.qualifier != "=":
                # A censored result can only fail if the entire accepted range is ruled out.
                low = cert.certified_ppm - policy.crm_max_z * cert.sd_ppm
                high = cert.certified_ppm + policy.crm_max_z * cert.sd_ppm
                wrong = a.value_ppm <= low if a.qualifier == "<" else a.value_ppm >= high
                result.z_score, result.pass_flag = None, False if wrong else None
                result.warn_flag = None
        elif sample_type == SampleType.BLANK.value:
            dl = detection_limit(a)
            cap = ceilings.get((a.element, a.method_code)) or ceilings.get((a.element, ""))
            threshold = cap if cap is not None else (policy.blank_dl_multiple * dl if dl is not None else None)
            result = QAQCBatch(
                qaqc_type=QAQCType.BLANK, expected_val=0.0, lower_dl=dl, tolerance=threshold, **common
            )
            # A bound is not a measured value. It proves a pass/fail only if
            # the entire feasible interval lies on one side of the blank limit.
            if a.qualifier == "<":
                result.pass_flag = True if cap is not None and a.value_ppm <= cap else None
            elif a.qualifier == ">":
                result.pass_flag = False if threshold is not None and a.value_ppm >= threshold else None
        else:
            key = (info.at[a.sample_id, "parent_sample_id"], a.element, a.method_code)
            if key not in originals.index:
                continue
            parent = originals.loc[key]
            result = QAQCBatch(
                qaqc_type=DUPLICATE_KIND[sample_type], expected_val=parent["value_ppm"],
                lower_dl=detection_limit(a), tolerance=policy.duplicate_limits[DUPLICATE_KIND[sample_type]], **common,
            )
            if a.qualifier != "=" or parent["qualifier"] != "=":
                # Identical detection limits do not demonstrate duplicate precision.
                result.pass_flag = None
        out.append(result)
    return out


STATUS_KEYS = ["batch_id", "element", "method_code"]
DUPLICATE_TYPES = [kind.value for kind in DUPLICATE_KIND.values()]


def batch_status(qaqc: pd.DataFrame, policy: Policy = DEFAULT) -> pd.DataFrame:
    """
    One verdict per batch, element and method: 'passed', 'failed' or 'not_checked'.

    A failed standard or blank fails the batch. Pulp duplicates fail it only as a set: at least
    duplicate_min_pairs judged pairs, with fewer than duplicate_required_share passing. Field duplicates
    never fail it, because they mostly measure how uneven the ground is, not the laboratory.
    Failed pairs that do not fail the batch are counted in 'duplicates_to_review', and controls
    that could not be judged in 'inconclusive'.
    """
    rows = []
    for key, group in qaqc.groupby(STATUS_KEYS, sort=True):
        judged = group[group["pass_flag"].notna()]
        reasons = [
            f"{kind} failed" for kind in ("crm", "blank")
            if judged.loc[judged["qaqc_type"] == kind, "pass_flag"].eq(False).any()
        ]
        review = 0
        for kind, pairs in judged[judged["qaqc_type"].isin(DUPLICATE_TYPES)].groupby("qaqc_type"):
            share = float(pairs["pass_flag"].astype(bool).mean())
            as_a_set = kind == QAQCType.PULP_DUPLICATE.value and len(pairs) >= policy.duplicate_min_pairs
            if as_a_set and share < policy.duplicate_required_share:
                reasons.append(f"{share:.0%} of {len(pairs)} {kind} pairs within limits")
            else:
                review += int(pairs["pass_flag"].eq(False).sum())
        passed = bool(judged["pass_flag"].eq(True).any())
        status = "failed" if reasons else ("passed" if passed else "not_checked")
        rows.append([*key, status, "; ".join(reasons), review, len(group) - len(judged)])
    return pd.DataFrame(rows, columns=[*STATUS_KEYS, "status", "reason", "duplicates_to_review", "inconclusive"])
