"""Clonability checks read committed source only; no historical Git objects, ZIPs or database."""

import subprocess
import sys
from pathlib import Path

from scripts.ml import build_full_handoff, check_clone

ROOT = Path(__file__).resolve().parents[1]


def test_versioned_delivery_matches_runnable_sources():
    assert check_clone.check(ROOT) >= 30


def test_source_export_does_not_require_old_git_objects_or_local_zip(monkeypatch):
    def forbidden(*a, **kw):
        raise AssertionError("No old Git objects or external source needed")

    monkeypatch.setattr(build_full_handoff.subprocess, "check_output", forbidden)
    files, manifest = build_full_handoff.from_versioned_tree(ROOT)
    assert not manifest["training_archive_included"]
    assert "integracion/archivos-nuevos/app/api/v1/routes/ml.py" in files
    assert "integracion/archivos-nuevos/app/models/ml_batch.py" in files
    assert "ENTRENAMIENTO/synkmetrix-ml-offline.zip" not in files


def test_pure_runner_never_discovers_crm_database_suites():
    prohibited = {"test_ml_api.py", "test_ml_batches.py", "test_ml_annotations.py", "test_ml_artifact_registry.py",
                  "test_ml_core_reader.py", "test_ml_prospective_ledger.py", "conftest.py"}
    assert not {Path(p).name for p in check_clone.PURE_TESTS} & prohibited


def test_checker_import_does_not_start_driver_orm_or_scientific_runtime():
    code = "import sys; from scripts.ml.check_clone import check; assert not {'app.main','app.db.session','psycopg','sqlalchemy','sklearn'} & set(sys.modules)"
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, timeout=20)
    assert result.returncode == 0
