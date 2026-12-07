"""Offline ML-15 orchestration. Labels outside fit/calibration remain opaque.

The runtime is injected so contract tests never fit or load an estimator.
"""

from collections import Counter
from datetime import UTC, datetime
from hashlib import sha256

from app.ml.dataset_export import canonical_json
from app.ml.evaluation_signing import seal, unseal
from app.ml.export_files import read_private_file, write_private_document
from app.ml.model_evaluation import (
    VERSION,
    parse_predictions,
    rowset_sha,
    selective_records,
)
from app.ml.pipelines import TASKS, feature_matrix, recipe
from app.ml.taxonomy import ClassificationState, classify_rejection

DOMAIN = "training-run-v1"


def digest(value):
    return sha256(canonical_json(value)).hexdigest()


def inputs(context, candidate):
    """Read only train/calibration targets; validate features before runtime creation."""
    task, partitions = context.plan["task"], context.plan["partitions"]
    if TASKS.get(candidate) != task:
        raise ValueError("Candidato incompatible")
    all_keys = set(context.metadata)
    selected = set(partitions["train"])
    if task == "p2":
        selected.update(partitions["calibration"])
    labels = selective_records(context.payload("targets.jsonl"), selected=selected, all_keys=all_keys, kind="targets")
    features = selective_records(context.payload("features.jsonl"), selected=all_keys, all_keys=all_keys, kind="features")
    for phase in ("train", "calibration") if task == "p2" else ("train",):
        values = [labels[key] for key in partitions[phase]]
        classes = context.criteria["classes"]
        if any(type(v) is not type(classes[0]) or v not in classes for v in values):
            raise ValueError("Etiquetas de ajuste incompatibles")
        counts = Counter(values)
        if any(counts[c] < context.criteria["minimum_class_rows"] for c in classes):
            raise ValueError("Soporte insuficiente en ajuste o calibracion")
    for phase in partitions:
        feature_matrix(task, [features[key] for key in partitions[phase]])
    return features, labels


def preflight(context, candidate):
    inputs(context, candidate)
    return {"status": "structural_preflight_passed", "candidate_id": candidate,
            "package_id": context.plan["package_id"], "plan_id": context.plan["plan_id"],
            "purpose": context.manifest["purpose"], "limits": context.plan["future_runner_limits"],
            "training_executed": False, "test_labels_inspected": False}


def reserve_attempt(context, candidate):
    """Exclusive reservations across destinations; failed attempts count toward budget."""
    for index in range(context.plan["future_runner_limits"]["max_trials"]):
        path = f"training-attempts/{context.plan['plan_id']}/trial-{index}.json"
        try:
            write_private_document(context.root, path, seal(
                {"candidate_id": candidate, "created_at": datetime.now(UTC).isoformat()},
                secret=context.secret, domain="training-attempt-v1", id_field="attempt_id"))
            return path
        except FileExistsError:
            continue
    raise ValueError("Presupuesto de intentos agotado; no reutilices test para otro estudio")


def execute(context, candidate, *, runtime, destination, provenance, approval_sha256):
    """Trusted worker only. No estimator loading; output manifest is written last."""
    features, labels = inputs(context, candidate)
    task, partitions = context.plan["task"], context.plan["partitions"]
    seed = context.plan["future_runner_limits"]["seed"]
    spec = recipe(candidate, seed=seed)

    def matrix(phase):
        return feature_matrix(task, [features[key] for key in partitions[phase]])

    fitted = runtime.fit(candidate, seed, matrix("train"), [labels[k] for k in partitions["train"]])
    base_bytes = runtime.dump(fitted)
    predictor = fitted
    calibrated_bytes = None
    if task == "p2":
        predictor = runtime.calibrate(fitted, matrix("calibration"), [labels[k] for k in partitions["calibration"]])
        calibrated_bytes = runtime.dump(predictor)
    for blob in (base_bytes, calibrated_bytes):
        if blob is not None and (not isinstance(blob, bytes) or not 0 < len(blob) <= 64*1024*1024):
            raise ValueError("Artefacto fuera de limite")

    common = {"pipeline_sha256": digest(spec), "fit_code_sha256": provenance["source_sha256"],
              "fit_environment_sha256": digest(provenance["environment"])}
    artifacts = common | {"model_sha256": sha256(calibrated_bytes or base_bytes).hexdigest(),
                          "pipeline_sha256": sha256(base_bytes).hexdigest(),
                          "calibrator_sha256": sha256(calibrated_bytes).hexdigest() if calibrated_bytes else None,
                          "decision_policy_sha256": digest({"task": task, "policy": "argmax" if task == "p1" else "positive-class-1"}),
                          "training_rows_sha256": rowset_sha(partitions["train"]),
                          "calibration_rows_sha256": rowset_sha(partitions["calibration"]) if task == "p2" else None}
    baseline = context.plan["comparison"]["candidate_ids"][0]
    prevalence = sum(labels[k] for k in partitions["train"])/len(partitions["train"]) if task == "p2" else None
    reference = {"candidate": baseline, "prevalence": prevalence}
    reference_hash = digest(reference)
    baseline_artifacts = common | {"pipeline_sha256": reference_hash, "model_sha256": reference_hash,
                                  "decision_policy_sha256": reference_hash, "calibrator_sha256": None,
                                  "calibration_rows_sha256": None,
                                  "training_rows_sha256": rowset_sha(partitions["train"]) if task == "p2" else None}

    def baseline_value(key):
        if task == "p2":
            return prevalence
        row = features[key]
        result = classify_rejection(row["source"], row["code"] or None, row["normalized_text"] or None)
        return result.category.value if (result.state == ClassificationState.CLASSIFIED
                                         and not result.review_required and result.category) else None

    files = {}

    def write(name, data):
        write_private_document(context.root, f"{destination}/{name}", data)
        files[name] = sha256(data).hexdigest()

    write("pipeline.skops", base_bytes)
    if calibrated_bytes:
        write("calibrated.skops", calibrated_bytes)
    write("recipe.json", canonical_json(spec))
    write("baseline.json", canonical_json(reference))
    for phase in ("selection", "test"):
        values = runtime.predict(predictor, task, matrix(phase))
        if len(values) != len(partitions[phase]):
            raise ValueError("Predicciones incompletas")
        for name, policy, predictions in ((candidate, artifacts, values),
                                           (baseline, baseline_artifacts, [baseline_value(k) for k in partitions[phase]])):
            data = canonical_json({"version": VERSION, "task": task, "package_id": context.plan["package_id"],
                                   "plan_id": context.plan["plan_id"], "candidate_id": name, "phase": phase,
                                   "artifacts": policy,
                                   "rows": [{"row_key": k, "prediction": v} for k, v in zip(partitions[phase], predictions, strict=True)]})
            parse_predictions(data, context, phase=phase)
            write(f"{'reserved' if phase == 'test' else phase}-{name}.json", data)
    report = {"version": DOMAIN, "package_id": context.plan["package_id"], "plan_id": context.plan["plan_id"],
              "criteria_sha256": context.criteria_sha256, "candidate_id": candidate, "files": files,
              "provenance": provenance, "approval_sha256": approval_sha256,
              "model_file": "calibrated.skops" if task == "p2" else "pipeline.skops",
              "training_executed": True, "calibration_executed": task == "p2",
              "test_features_predicted": True, "test_labels_inspected": False, "activation_authorized": False}
    write_private_document(context.root, f"{destination}/completed.json",
                           seal(report, secret=context.secret, domain=DOMAIN, id_field="run_id"))
    return report


def verified_run(context, destination):
    report = unseal(read_private_file(context.root, f"{destination}/completed.json", max_bytes=128_000),
                    secret=context.secret, domain=DOMAIN, id_field="run_id")
    if any(report[field] != expected for field, expected in (
        ("package_id", context.plan["package_id"]), ("plan_id", context.plan["plan_id"]),
        ("criteria_sha256", context.criteria_sha256))):
        raise ValueError("Ejecucion pertenece a otro estudio")
    for name, expected in report["files"].items():
        if sha256(read_private_file(context.root, f"{destination}/{name}", max_bytes=64*1024*1024)).hexdigest() != expected:
            raise ValueError("Artefacto alterado")
    return report


def release_test(context, run, frozen, *, destination, provenance):
    report = verified_run(context, run)
    if report["provenance"] != provenance or frozen["candidate_id"] != report["candidate_id"]:
        raise ValueError("Cambio ejecutor o candidato congelado")
    if (frozen["package_id"] != context.plan["package_id"] or frozen["plan_id"] != context.plan["plan_id"]
            or frozen["criteria_sha256"] != context.criteria_sha256):
        raise ValueError("Congelacion de otro estudio")
    documents = []
    for candidate in (context.plan["comparison"]["candidate_ids"][0], report["candidate_id"]):
        data = read_private_file(context.root, f"{run}/reserved-{candidate}.json", max_bytes=32*1024*1024)
        parsed = parse_predictions(data, context, phase="test")
        if parsed["artifacts"] != frozen["artifacts"].get(candidate):
            raise ValueError("Artefactos distintos de la congelacion")
        documents.append((candidate, data))
    for candidate, data in documents:
        write_private_document(context.root, f"{destination}/{candidate}.json", data)
