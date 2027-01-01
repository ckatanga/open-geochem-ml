import json

import pytest

from open_geochem_ml.policies.policy import DEFAULT, Policy


def test_changed_rules_never_keep_the_same_name() -> None:
    strict = DEFAULT.with_changes(crm_max_z=2.0)
    assert strict.sha256 != DEFAULT.sha256 and strict.name != DEFAULT.name
    assert DEFAULT.with_changes(crm_max_z=3.0, conflicts=None).name == "default@1.0"


def test_policy_file_round_trip_and_refusals(tmp_path) -> None:
    path = tmp_path / "p.json"
    rules = {**DEFAULT.record(), "id": "kansanshi", "version": "2", "pulp_duplicate_limit": 0.15}
    path.write_text(json.dumps(rules))
    policy = Policy.from_file(path)
    assert policy.name == "kansanshi@2" and policy.pulp_duplicate_limit == 0.15
    for bad in ({**rules, "id": "default"}, {**rules, "typo_limit": 1}, {**rules, "crm_max_z": -1}, {"crm_max_z": 2}):
        path.write_text(json.dumps(bad))
        with pytest.raises(ValueError):
            Policy.from_file(path)


def test_a_policy_changes_the_verdict_but_not_the_evidence(tmp_path) -> None:
    from test_storage import assay, sample

    from open_geochem_ml.policies.qaqc import CRMCertificate
    from open_geochem_ml.store import GeochemStore

    with GeochemStore(tmp_path / "t.duckdb") as s:
        s.upsert_samples([sample("S1"), sample("STD", sample_type="crm", crm_id="C", latitude=None, longitude=None)])
        s.upsert_certificates([CRMCertificate(crm_id="C", element="Cu", certified_ppm=780, sd_ppm=25)])
        s.add_assays([assay("S1", "400"), assay("STD", "835")])  # z = 2.2
        before = s.trace("S1")
        assert s.decide().states.tolist() == ["used", "control"]
        strict = s.decide(policy=DEFAULT.with_changes(crm_max_z=2.0, failed_batches="warn", crm_warning_z=1.0))
        assert strict.summary["failed_batches"][0]["reason"] == "crm failed"
        assert s.trace("S1").equals(before)
