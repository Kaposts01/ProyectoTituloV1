"""ML-15 tests use inert doubles only: no learned estimators or scientific imports."""

import copy
import json
import os
import subprocess
import sys
from dataclasses import replace

import pytest
from test_ml_model_evaluation import setup_study

from app.ml import export_files, training, training_limits, training_runtime
from app.ml.dataset_export import canonical_json
from app.ml.model_evaluation import evaluate, parse_predictions
from app.ml.training_limits import run_limited
from scripts.ml.train_models import authorize


@pytest.fixture
def context(tmp_path, monkeypatch):
    monkeypatch.setattr(export_files, "_permissions", lambda *a, **kw: None)
    return setup_study(tmp_path / "private")[0]


class InertRuntime:
    def __init__(self):
        self.calls = []

    def fit(self, candidate, seed, x, y):
        self.calls.append(("fit", copy.deepcopy(x), list(y)))
        return "inert-base"

    def calibrate(self, fitted, x, y):
        assert fitted == "inert-base"
        self.calls.append(("calibrate", copy.deepcopy(x), list(y)))
        return "inert-calibrated"

    def dump(self, obj):
        return obj.encode("ascii")

    def predict(self, obj, task, x):
        self.calls.append(("predict", copy.deepcopy(x)))
        return [0.5 if task == "p2" else "FUNDS"] * len(x)


PROVENANCE = {"source_sha256": "e"*64, "environment": {"test": "inert"}, "revision": "a"*40}


def run(context, candidate="logistic", runtime=None, destination="run"):
    return training.execute(context, candidate, runtime=runtime or InertRuntime(), destination=destination,
                            provenance=PROVENANCE, approval_sha256="c"*64)


def test_fit_and_calibration_are_separate_and_test_targets_remain_opaque(context, monkeypatch):
    original = context.payload
    outside = set(context.plan["partitions"]["selection"] + context.plan["partitions"]["test"])

    def payload(self, name):
        if name != "targets.jsonl":
            return original(name)
        # Non-selected target values are deliberately invalid JSON. Header-only reading must pass.
        return b"\n".join(line[:line.index(b',"target":')]+b',"target":DO_NOT_PARSE}'
                          if json.loads(line)["row_key"] in outside else line
                          for line in original(name).splitlines())

    monkeypatch.setattr(type(context), "payload", payload)
    runtime = InertRuntime()
    report = run(context, runtime=runtime)
    assert [c[0] for c in runtime.calls] == ["fit", "calibrate", "predict", "predict"]
    assert report["test_labels_inspected"] is False
    assert report["calibration_executed"] is True
    assert training.verified_run(context, "run")["training_executed"]


@pytest.mark.parametrize("candidate", ["logistic", "hist_gradient_boosting"])
def test_outputs_compatible_with_existing_evaluator(context, candidate):
    report = run(context, candidate)
    parsed = []
    for name in ("train_prevalence", candidate):
        data = export_files.read_private_file(context.root, f"run/selection-{name}.json", max_bytes=1_000_000)
        parsed.append(parse_predictions(data, context, phase="selection"))
    assert parsed[1]["artifacts"]["model_sha256"] == report["files"][report["model_file"]]
    assert parsed[1]["artifacts"]["pipeline_sha256"] == report["files"]["pipeline.skops"]
    assert parsed[1]["artifacts"]["calibrator_sha256"] == report["files"]["calibrated.skops"]
    if candidate == "logistic":
        # Selection requires all three P2 comparators; use a second independently recorded inert candidate.
        run(context, "hist_gradient_boosting", destination="other")
        data = export_files.read_private_file(context.root, "other/selection-hist_gradient_boosting.json", max_bytes=1_000_000)
        parsed.append(parse_predictions(data, context, phase="selection"))
        evaluate(context, parsed, phase="selection")


def test_p1_never_calibrates(tmp_path, monkeypatch):
    monkeypatch.setattr(export_files, "_permissions", lambda *a, **kw: None)
    context = setup_study(tmp_path / "p1", "p1")[0]
    runtime = InertRuntime()
    report = run(context, "char_tfidf_logistic", runtime)
    assert not report["calibration_executed"]
    assert "calibrate" not in [call[0] for call in runtime.calls]


def test_support_failure_prevents_fit(context):
    criteria = context.criteria | {"minimum_class_rows": 1000}
    with pytest.raises(ValueError, match="Soporte"):
        run(replace(context, criteria=criteria))
    assert not (context.root / "run/completed.json").exists()


def test_bad_probabilities_cannot_complete(context):
    class Bad(InertRuntime):
        def predict(self, *args):
            return [float("nan")]*16
    with pytest.raises(ValueError):
        run(context, runtime=Bad())
    assert not (context.root / "run/completed.json").exists()


def test_failed_fit_never_completes(context):
    class Bad(InertRuntime):
        def fit(self, *args):
            raise ValueError("inert failure")
    with pytest.raises(ValueError):
        run(context, runtime=Bad())
    with pytest.raises(ValueError):
        training.verified_run(context, "run")


def test_trial_budget_is_shared_across_destinations(context):
    limit = context.plan["future_runner_limits"]["max_trials"]
    for _ in range(limit):
        training.reserve_attempt(context, "logistic")
    with pytest.raises(ValueError, match="Presupuesto"):
        training.reserve_attempt(context, "hist_gradient_boosting")


def frozen_for(context):
    artifacts = {}
    for candidate in ("train_prevalence", "logistic"):
        data = export_files.read_private_file(context.root, f"run/reserved-{candidate}.json", max_bytes=1_000_000)
        artifacts[candidate] = parse_predictions(data, context, phase="test")["artifacts"]
    return {"package_id": context.plan["package_id"], "plan_id": context.plan["plan_id"],
            "criteria_sha256": context.criteria_sha256, "candidate_id": "logistic", "artifacts": artifacts}


def test_release_only_frozen_predictions_without_opening_labels(context):
    run(context)
    training.release_test(context, "run", frozen_for(context), destination="released", provenance=PROVENANCE)
    assert (context.root / "released/logistic.json").exists()
    assert not (context.root / "receipts").exists()


@pytest.mark.parametrize("change", ["candidate", "artifacts", "plan", "environment"])
def test_release_rejects_mismatches(context, change):
    run(context)
    frozen, provenance = frozen_for(context), dict(PROVENANCE)
    if change == "candidate":
        frozen["candidate_id"] = "hist_gradient_boosting"
    elif change == "artifacts":
        frozen["artifacts"]["logistic"]["model_sha256"] = "0"*64
    elif change == "plan":
        frozen["plan_id"] = "0"*64
    else:
        provenance["environment"] = {"other": True}
    with pytest.raises(ValueError):
        training.release_test(context, "run", frozen, destination="released", provenance=provenance)
    assert not (context.root / "released").exists()


def test_artifact_tampering_detected(context):
    run(context)
    (context.root / "run/pipeline.skops").write_bytes(b"tampered")
    with pytest.raises(ValueError):
        training.verified_run(context, "run")


@pytest.mark.parametrize("execute_requested,allow_real", [(False, False), (True, False), (True, True)])
def test_cli_cannot_fit_synthetic_packages(context, execute_requested, allow_real):
    with pytest.raises(ValueError):
        authorize(context, execute_requested=execute_requested, allow_real=allow_real, approval=b"reviewed")


@pytest.mark.skipif(os.name != "nt", reason="Windows hard limits")
def test_os_gate_and_timeout_with_harmless_stdlib_child(tmp_path):
    limits = {"seed": 17, "max_threads": 1, "max_memory_mb": 256, "max_fit_seconds": 5}
    run_limited([sys.executable, "-c", "import sys; assert sys.stdin.buffer.readline()==b'RUN\\n'"], cwd=tmp_path, limits=limits)
    limits["max_fit_seconds"] = 1
    with pytest.raises(subprocess.TimeoutExpired):
        run_limited([sys.executable, "-c", "import sys,time; sys.stdin.buffer.readline(); time.sleep(30)"], cwd=tmp_path, limits=limits)


def test_module_imports_and_cli_help_do_not_import_scientific_runtime():
    script = "import sys; from scripts.ml.train_models import main; assert not {'sklearn','numpy','skops'} & set(sys.modules); main(['--help'])"
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, timeout=20, check=False)
    assert result.returncode == 0


def test_completed_manifest_is_signed(context):
    run(context)
    path = context.root / "run/completed.json"
    doc = json.loads(path.read_bytes())
    doc["activation_authorized"] = True
    path.write_bytes(canonical_json(doc))
    with pytest.raises(ValueError):
        training.verified_run(context, "run")


def test_runtime_uses_positive_class_one_even_when_class_order_is_reversed(monkeypatch):
    monkeypatch.setattr(training_runtime, "check_environment", lambda: None)

    class InertProbabilities:
        def __getitem__(self, item):
            assert item == (slice(None), 0)
            return self

        def tolist(self):
            return [0.75]

    class InertPredictor:
        classes_ = (1, 0)

        def predict_proba(self, x):
            return InertProbabilities()

    assert training_runtime.ScientificRuntime().predict(InertPredictor(), "p2", [[0]]) == [0.75]


def test_no_scientific_factory_is_called_before_environment_validation(monkeypatch):
    monkeypatch.setattr(training_runtime, "environment", lambda: {"packages": {}})
    with pytest.raises(ValueError, match="entorno"):
        training_runtime.ScientificRuntime()


def test_failed_job_attachment_never_opens_gate_and_kills_child(monkeypatch, tmp_path):
    class InertChild:
        pid = 1234
        killed = False

        def communicate(self, *a, **kw):
            pytest.fail("Gate must stay closed")

        def poll(self):
            return None

        def kill(self):
            self.killed = True

        def wait(self, **kw):
            assert self.killed

    child = InertChild()
    monkeypatch.setattr(training_limits.subprocess, "Popen", lambda *a, **kw: child)

    def fail(*args):
        raise OSError("inert attachment failure")

    monkeypatch.setattr(training_limits, "attach_job", fail)
    if os.name != "nt":
        pytest.skip("Windows gate")
    with pytest.raises(OSError):
        run_limited(["inert"], cwd=tmp_path,
                    limits={"seed": 17, "max_threads": 1, "max_memory_mb": 128, "max_fit_seconds": 1})
    assert child.killed


def test_duplicate_destination_is_never_overwritten(context):
    run(context)
    original = (context.root / "run/completed.json").read_bytes()
    with pytest.raises(FileExistsError):
        run(context)
    assert (context.root / "run/completed.json").read_bytes() == original
