"""Judge the QC samples that sit inside each lab batch."""

import pandas as pd

from open_geochem_ml.qaqc import BLANK_DL_MULTIPLE, MAX_CRM_Z, QAQCBatch, QAQCType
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
                # A censored result can only fail if the entire accepted range is ruled out.
                low = cert.certified_ppm - MAX_CRM_Z * cert.sd_ppm
                high = cert.certified_ppm + MAX_CRM_Z * cert.sd_ppm
                wrong = a.value_ppm <= low if a.qualifier == "<" else a.value_ppm >= high
                result.z_score, result.pass_flag = None, False if wrong else None
                result.warn_flag = None
        elif sample_type == SampleType.BLANK.value:
            dl = detection_limit(a)
            cap = ceilings.get((a.element, a.method_code)) or ceilings.get((a.element, ""))
            result = QAQCBatch(
                qaqc_type=QAQCType.BLANK, expected_val=0.0, lower_dl=dl, tolerance=cap, **common
            )
            # A bound is not a measured value. It proves a pass/fail only if
            # the entire feasible interval lies on one side of the blank limit.
            threshold = cap if cap is not None else (BLANK_DL_MULTIPLE * dl if dl is not None else None)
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
                lower_dl=detection_limit(a), **common,
            )
            if a.qualifier != "=" or parent["qualifier"] != "=":
                # Identical detection limits do not demonstrate duplicate precision.
                result.pass_flag = None
        out.append(result)
    return out
