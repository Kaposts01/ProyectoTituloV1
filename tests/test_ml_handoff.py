"""Full handoff contains text and references only; tests never start the handed-off app."""

import hashlib
import io
import json
import zipfile

import pytest

from scripts.ml import build_full_handoff as build
from scripts.ml.verify_full_handoff import inspect_target, safe_file, verify


class FakeRepository:
    def __init__(self):
        self.data = {ref: {} for ref in (build.BASE, build.ML, build.OFFLINE)}
        for path in build.SHARED:
            self.data[build.BASE][path] = b"advanced base; keep it\n"
        paths = ["app/ml/taxonomy.py", "app/ml/recommendation.py", "scripts/ml/monitor_rejections.py", "tests/test_ml_api.py",
                 *(f"app/services/{n}.py" for n in build.SERVICES), *(f"app/models/{n}.py" for n in build.MODELS),
                 "app/api/v1/routes/ml.py", "frontend/.env.example", *(f"frontend/src/features/recovery/{n}" for n in (
                     "RecoveryPilot.tsx", "RecoveryPilot.test.tsx", "pilotContract.ts", "recoveryPilot.css")),
                 *(f"alembic/versions/{n}.py" for n in build.MIGRATIONS),
                 "docs/planning/ml-rechazos/ML-11-API-PERMISOS.md", "docs/planning/ml-rechazos/QA-2026-11-24.md",
                 "docs/planning/ml-rechazos/qa-audit-2026-11-24.json", "docs/decisions/ADR-002-motor-rechazos-asistido.md"]
        for path in paths:
            self.data[build.ML][path] = ("original "+path).encode()
        self.data[build.OFFLINE] = {"app/ml/taxonomy.py": b"latest reviewed pure source",
                                    "scripts/ml/extract_snapshot.py": b"extractor source",
                                    "docs/planning/ml-offline/GUIA-SOCIO.md": b"current guide",
                                    **{name: b"locked" for name in ("requirements-ml.lock", "requirements-extract.lock", "requirements-offline.lock")}}

    def paths(self, ref, prefix):
        return [p for p in self.data[ref] if p.startswith(prefix)]

    def read(self, ref, path):
        return self.data[ref][path]

    def git(self, *args):
        assert args[0] == "diff"
        return b"diff --git a/app/core/config.py b/app/core/config.py\n"


def package(tmp_path, monkeypatch):
    training = b"inert nested zip for test; never executed"
    monkeypatch.setattr(build, "TRAINING_SHA", hashlib.sha256(training).hexdigest())
    repo = FakeRepository()
    files, manifest = build.assemble(repo, training_zip=training, readme=b"Current instructions", tools=b"# verifier", builder=b"# source")
    with zipfile.ZipFile(io.BytesIO(build.zip_bytes(files))) as zipped:
        zipped.extractall(tmp_path)
    return repo, files, manifest


def test_full_source_roles_and_no_old_shared_crm_replacements(tmp_path, monkeypatch):
    _, files, manifest = package(tmp_path, monkeypatch)
    assert files["integracion/archivos-nuevos/app/ml/taxonomy.py"] == b"latest reviewed pure source"
    for path in ("app/api/v1/routes/ml.py", "app/services/ml_batches.py", "app/models/ml_prospective.py"):
        assert "integracion/archivos-nuevos/"+path in files
    for path in build.SHARED:
        assert "integracion/archivos-nuevos/"+path not in files
    assert len([p for p in files if p.startswith("integracion/parches/")]) == 6
    assert manifest["production_inference_ready"] is False and manifest["models_trained"] is False
    verify(tmp_path)


def test_migrations_and_database_tests_are_references_not_autodiscovered(tmp_path, monkeypatch):
    _, files, _ = package(tmp_path, monkeypatch)
    assert all(p.endswith(".reference") for p in files if p.startswith(("integracion/pruebas/", "integracion/migraciones-a-reconciliar/")))
    assert not any(p.startswith("alembic/") or p.endswith("test_ml_api.py") for p in files)
    assert "integracion/pruebas/tests/test_ml_api.py.reference" in files


def test_no_personal_skills_env_or_local_qa_data_are_selected(tmp_path, monkeypatch):
    _, files, _ = package(tmp_path, monkeypatch)
    assert not any("QA-2026-11-24" in p or "qa-audit-2026-11-24" in p for p in files)
    assert not any(p.startswith((".agents/", ".opencode/", ".local/")) or p.endswith("/.env") for p in files)


def test_advanced_target_differences_are_reported_without_modification(tmp_path, monkeypatch):
    package_root, repo_root = tmp_path/"handoff", tmp_path/"advanced"
    repo, _, _ = package(package_root, monkeypatch)
    repo_root.mkdir()
    for path, data in repo.data[build.BASE].items():
        target = repo_root/path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    target = repo_root/"app/core/config.py"
    target.write_bytes(b"more advanced; never overwrite")
    result = inspect_target(package_root, repo_root)
    assert next(r for r in result if r["path"] == "app/core/config.py")["status"] == "review-required"
    assert next(r for r in result if r["path"] == "app/ml/taxonomy.py")["status"] == "new-target"
    assert target.read_bytes() == b"more advanced; never overwrite"


@pytest.mark.parametrize("name", ["../secret", ".env", ".env.local", ".ENV.PRODUCTION", "C:/secret"])
def test_checker_refuses_sensitive_or_escaping_paths(tmp_path, name):
    with pytest.raises(ValueError):
        safe_file(tmp_path, name)


def test_verifier_rejects_tampering_and_unexpected_files(tmp_path, monkeypatch):
    _, _, _ = package(tmp_path, monkeypatch)
    extra = tmp_path/"unreviewed.py"
    extra.write_bytes(b"no execution")
    with pytest.raises(ValueError, match="Inventario"):
        verify(tmp_path)
    extra.unlink()
    (tmp_path/"README.md").write_bytes(b"changed")
    with pytest.raises(ValueError, match="alterada"):
        verify(tmp_path)


def test_unknown_training_archive_is_rejected():
    with pytest.raises(ValueError, match="entrenamiento"):
        build.assemble(FakeRepository(), training_zip=b"wrong zip", readme=b"", tools=b"", builder=b"")


def test_archive_is_deterministic(tmp_path, monkeypatch):
    _, files, _ = package(tmp_path, monkeypatch)
    assert build.zip_bytes(files) == build.zip_bytes(files)
    assert set(json.loads(files["ENTREGA.json"])["files"]) == set(files)-{"ENTREGA.json"}
