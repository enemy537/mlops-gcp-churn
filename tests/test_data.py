import pytest

from churn.data import generate
from churn.drift import drift_report
from churn.lineage import dataframe_sha256, write_snapshot
from churn.validate import DataValidationError, assert_valid, validate


def test_generator_is_deterministic():
    assert dataframe_sha256(generate(500, seed=7)) == dataframe_sha256(generate(500, seed=7))


def test_clean_batch_passes_validation():
    checks = assert_valid(generate(2_000))
    assert all(c.passed for c in checks)


def test_new_category_beyond_tolerance_blocks():
    df = generate(2_000, profile="new_product")
    with pytest.raises(DataValidationError, match="internet_service"):
        assert_valid(df)


def test_small_unknown_share_only_warns():
    df = generate(2_000)
    df.loc[df.index[:5], "region"] = "mars"
    failed = [c for c in validate(df) if not c.passed]
    assert [c.severity for c in failed] == ["warn"]


def test_snapshot_is_content_addressed_and_idempotent(tmp_path):
    df = generate(1_000)
    a = write_snapshot(df, str(tmp_path), ["x"])
    b = write_snapshot(df.sample(frac=1, random_state=3), str(tmp_path), ["y"])  # shuffled
    assert a["uri"] == b["uri"] and a["sources"] == ["x"]


@pytest.mark.parametrize("profile,feature", [
    ("price_increase", "monthly_charges"),
    ("new_product", "internet_service"),
    ("contract_mix", "contract"),
])
def test_drift_detects_the_feature_that_moved(profile, feature):
    rep = drift_report(generate(5_000, seed=1), generate(5_000, seed=2, profile=profile))
    assert rep.iloc[0]["feature"] == feature and rep.iloc[0]["status"] == "drift"


def test_no_drift_on_same_process():
    rep = drift_report(generate(5_000, seed=1), generate(5_000, seed=2))
    assert (rep.status == "ok").all()


def test_cli_stdout_is_pure_json(tmp_path, capsys):
    import json

    from churn.cli import main
    out = tmp_path / "d.parquet"
    print("noise from a library")  # before main: must not matter
    capsys.readouterr()
    main(["generate", "--out", str(out), "--n", "1500"])
    main(["validate", "--in", str(out)])  # prints check lines -> stderr
    captured = capsys.readouterr()
    docs = [json.loads(d) for d in captured.out.replace("}\n{", "}\x00{").split("\x00")]
    assert docs[0]["rows"] == 1500 and "PASS" in captured.err
