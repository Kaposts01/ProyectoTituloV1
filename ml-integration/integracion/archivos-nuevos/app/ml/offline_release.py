"""Deterministic, explicit allowlist release. No checkout, secrets, skills or migrations."""

import hashlib
import io
import json
import re
import zipfile
from pathlib import Path

MODULES = ("__init__", "taxonomy", "annotation_contract", "temporal_dataset", "dataset_export", "export_snapshot",
           "export_files", "evaluation_protocol", "evaluation_package", "evaluation_metrics", "evaluation_signing",
           "model_evaluation", "pipelines", "artifacts", "training", "training_limits", "training_runtime",
           "extraction", "extraction_db")
COMMANDS = ("export_dataset", "prepare_evaluation", "evaluate_models", "train_models", "prepare_artifacts",
            "extract_snapshot", "report_results", "bootstrap_offline")
TESTS = ("test_ml_taxonomy", "test_ml_annotation_contract", "test_ml_temporal_dataset", "test_ml_dataset_export",
         "test_ml_evaluation", "test_ml_model_evaluation", "test_ml_artifacts", "test_ml_training",
         "test_ml_extraction", "test_toku_rejection_codes", "test_rejection_format")
FILES = ("app/__init__.py", "app/services/__init__.py", "app/services/rejection_format.py", "requirements-ml.lock", "requirements-extract.lock",
         "requirements-offline.lock", "ruff.toml", *(f"app/ml/{m}.py" for m in MODULES),
         *(f"scripts/ml/{m}.py" for m in COMMANDS), *(f"tests/{m}.py" for m in TESTS),
         *(f"app/services/{m}_rejection_codes.py" for m in ("vp", "toku", "payku")))


def payloads(root, wheelhouse):
    files = {}
    for name in FILES:
        path = root/name
        if path.is_symlink() or not path.is_file():
            raise ValueError("Archivo requerido ausente o enlace")
        files[name] = path.read_bytes().replace(b"\r\n", b"\n")
    files["README.md"] = (root/"docs/planning/ml-offline/GUIA-SOCIO.md").read_bytes().replace(b"\r\n", b"\n")
    files["requirements.lock"] = files["requirements-offline.lock"]
    files[".gitignore"] = b".local/\n__pycache__/\n.pytest_cache/\n*.pyc\n"
    files["pytest.ini"] = b"[pytest]\npythonpath = . tests\ntestpaths = tests\n"
    expected = {}
    for name in ("requirements-ml.lock", "requirements-extract.lock"):
        for line in files[name].decode("utf-8").splitlines():
            match = re.fullmatch(r"([A-Za-z0-9_-]+)==([^ ]+) --hash=sha256:([a-f0-9]{64})", line)
            if match:
                package, version, digest = match.groups()
                expected[package.lower().replace("-", "_")] = (version, digest)
    seen = set()
    if wheelhouse.is_symlink() or not wheelhouse.is_dir():
        raise ValueError("Wheelhouse requerido")
    for wheel in sorted(wheelhouse.iterdir()):
        if wheel.is_symlink() or not wheel.is_file() or wheel.suffix != ".whl":
            raise ValueError("Wheelhouse debe contener solo wheels revisados")
        package, version, *_ = wheel.name.split("-")
        key = package.lower().replace("-", "_")
        if key in seen or key not in expected or expected[key] != (version, hashlib.sha256(wheel.read_bytes()).hexdigest()):
            raise ValueError("Wheel no corresponde al lock")
        seen.add(key)
        files["wheels/"+wheel.name] = wheel.read_bytes()
    if seen != set(expected):
        raise ValueError("Faltan dependencias para instalacion offline")
    return files


def archive(root: Path, wheelhouse: Path, *, source_revision: str):
    files = payloads(root, wheelhouse)
    manifest = {"version": "synkmetrix-ml-offline-v1", "source_revision": source_revision,
                "platform": "Windows-AMD64-CPython-3.14", "training_executed": False,
                "files": {name: {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
                          for name, data in sorted(files.items())}}
    files["RELEASE.json"] = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as zipped:
        for name, data in sorted(files.items()):
            entry = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o100600 << 16
            zipped.writestr(entry, data)
    return stream.getvalue(), manifest
