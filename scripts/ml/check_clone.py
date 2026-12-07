"""Check the clonable delivery and run an explicit pure suite; never discovers CRM DB tests."""

import argparse
import ast
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from scripts.ml.verify_full_handoff import verify

ROOT = Path(__file__).resolve().parents[2]
PURE_TESTS = (
    "tests/test_ml_taxonomy.py", "tests/test_ml_annotation_contract.py", "tests/test_ml_temporal_dataset.py",
    "tests/test_ml_dataset_export.py", "tests/test_ml_evaluation.py", "tests/test_ml_model_evaluation.py",
    "tests/test_ml_artifacts.py", "tests/test_ml_recommendation.py", "tests/test_ml_batch_contract.py",
    "tests/test_ml_monitoring.py", "tests/test_ml_prospective.py", "tests/test_ml_training.py",
    "tests/test_ml_extraction.py", "tests/test_ml_offline_release.py", "tests/test_ml_handoff.py",
    "tests/test_ml_clone.py", "tests/test_toku_rejection_codes.py", "tests/test_rejection_format.py",
    "scripts/ml/tests/test_audit_readiness.py",
)


def check(root):
    manifest = verify(root/"ml-integration")
    # All root-pure sources must match the authoritative delivered versions. Shared CRM files stay untouched.
    checked = 0
    for name, record in manifest["files"].items():
        original = record.get("original_path") or ""
        if name.startswith("integracion/archivos-nuevos/") and (
            original.startswith(("app/ml/", "scripts/ml/")) or original == "app/services/ml_core_reader.py"
        ):
            target = root/original
            if target.read_bytes().replace(b"\r\n", b"\n") != (root/"ml-integration"/name).read_bytes().replace(b"\r\n", b"\n"):
                raise ValueError("Fuente ejecutable difiere de la entrega: "+original)
            ast.parse(target.read_text(encoding="utf-8"))
            checked += 1
    for name in PURE_TESTS:
        if not (root/name).is_file():
            raise ValueError("Prueba pura ausente: "+name)
    return checked


def main(argv=None):
    parser = argparse.ArgumentParser(description="Validar clon ML sin API, base, entrenamiento o modelos cargados")
    parser.add_argument("--test", action="store_true", help="Ejecutar solo lista pura explicita con --noconftest")
    args = parser.parse_args(argv)
    count = check(ROOT)
    print(f"Entrega clonable verificada: {count} fuentes ejecutables; sin consulta a bases")
    if args.test:
        (ROOT/".local").mkdir(exist_ok=True)
        # Keep each run separate: private ACL fixtures from another token/run must
        # not require recursively removing a prior protected directory to start QA.
        temporary = f"--basetemp=.local/pytest-clone-{uuid4().hex}"
        return subprocess.run([sys.executable, "-m", "pytest", *PURE_TESTS, "--noconftest",
                               temporary, "-q"], cwd=ROOT, check=False).returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
