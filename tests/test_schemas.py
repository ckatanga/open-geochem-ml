import pytest
from pydantic import ValidationError

from open_geochem_ml.core.results import AssayQualifier, AssayRaw, ConcentrationUnit
from open_geochem_ml.core.samples import Sample, SampleType
from open_geochem_ml.policies.qaqc import QAQCBatch, QAQCType


def test_sample_valid_drill_interval() -> None:
    s = Sample(
        sample_id="DDH01_001",
        project_id="PROJ_A",
        sample_type=SampleType.CORE,
        latitude=-12.81,
        longitude=28.21,
        hole_id="DDH01",
        from_m=10.0,
        to_m=12.0,
    )
    assert s.to_m == 12.0


def test_sample_invalid_interval_order_raises() -> None:
    with pytest.raises(ValidationError, match="must be greater than"):
        Sample(
            sample_id="DDH01_002",
            project_id="PROJ_A",
            sample_type=SampleType.CORE,
            latitude=-12.81,
            longitude=28.21,
            hole_id="DDH01",
            from_m=15.0,
            to_m=12.0,
        )


def test_sample_interval_without_hole_id_raises() -> None:
    with pytest.raises(ValidationError, match="'hole_id' is required"):
        Sample(
            sample_id="DDH01_003",
            project_id="PROJ_A",
            sample_type=SampleType.CORE,
            latitude=-12.81,
            longitude=28.21,
            from_m=0.0,
            to_m=2.0,
        )


def test_assay_raw_detection_limit_validation() -> None:
    with pytest.raises(ValidationError, match="cannot exceed lower_dl"):
        AssayRaw(
            assay_id="A1",
            sample_id="S1",
            batch_id="B1",
            method_code="ME-MS61",
            element="Au",
            raw_value="<0.05",
            numeric_value=0.05,
            qualifier=AssayQualifier.BELOW_DL,
            unit=ConcentrationUnit.PPM,
            lower_dl=0.01,
        )


def test_qaqc_auto_zscore_and_pass_flag() -> None:
    passing = QAQCBatch(
        batch_id="B1",
        lab_job_id="ALS_01",
        qaqc_type=QAQCType.CRM,
        element="Cu",
        crm_id="OREAS 45e",
        expected_val=780.0,
        expected_sd=25.0,
        measured_val=805.0,
    )
    assert passing.z_score == 1.0
    assert passing.pass_flag is True

    failing = QAQCBatch(
        batch_id="B1",
        lab_job_id="ALS_01",
        qaqc_type=QAQCType.CRM,
        element="Cu",
        crm_id="OREAS 45e",
        expected_val=780.0,
        expected_sd=25.0,
        measured_val=900.0,
    )
    assert failing.z_score == 4.8
    assert failing.pass_flag is False


def test_blank_and_duplicate_rules() -> None:
    base = dict(batch_id="B1", lab_job_id="J", element="Cu")
    blank = dict(base, qaqc_type="blank", expected_val=0.0)
    assert QAQCBatch(**blank, measured_val=4.0, lower_dl=1.0).pass_flag is True
    assert QAQCBatch(**blank, measured_val=500.0, lower_dl=1.0).pass_flag is False
    assert QAQCBatch(**blank, measured_val=500.0).pass_flag is None  # nothing to judge against
    dup = dict(base, expected_val=100.0, measured_val=125.0)
    assert QAQCBatch(**dup, qaqc_type="field_duplicate").pass_flag is True
    assert QAQCBatch(**dup, qaqc_type="pulp_duplicate").pass_flag is False


def test_sample_links_are_required() -> None:
    base = dict(sample_id="Q", project_id="P")
    with pytest.raises(ValidationError, match="crm_id"):
        Sample(**base, sample_type="crm")
    with pytest.raises(ValidationError, match="parent_sample_id"):
        Sample(**base, sample_type="duplicate")
    with pytest.raises(ValidationError, match="latitude"):
        Sample(**base, sample_type="soil")
