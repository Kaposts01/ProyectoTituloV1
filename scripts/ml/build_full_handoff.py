"""Full ML source handoff, not a CRM installer. Only Git objects and allowlisted files."""

import argparse
import hashlib
import io
import json
import subprocess
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = "924ef9e4f33d0a24d57065d624ea9b1fb3f87753"
ML = "f528bab0392bbc89e425f1ce0d0049a93442967a"
OFFLINE = "79a3b5bad7744eaf60de65fdc67a314f6f29071e"
TRAINING_SHA = "050577e2abb7536e3be3ffc9612c9f02e522e85557d264179fe361e7e8361de8"
STAGES = ("910873c", "a63ea99", "535c007", "120849c", "6619114", "3008900")
SHARED = (".env.example", "alembic/env.py", "app/core/config.py", "app/api/v1/router.py",
          "app/services/rbac.py", "frontend/src/AppCore.tsx", "frontend/src/features/recovery/GeneralRecoveryPage.tsx")
SERVICES = ("ml_artifacts", "ml_batches", "ml_core_reader", "ml_permissions", "ml_prospective", "rejection_annotations")
MODELS = ("rejection_annotation", "ml_artifact", "ml_batch", "ml_prospective")
MIGRATIONS = ("20261118_0082_scope_client_attributes", "20261124_0083_rejection_annotations",
              "20261125_0084_ml_artifact_registry", "20261125_0085_ml_shadow_batches",
              "20261125_0086_ml_api_permissions", "20261125_0087_ml_prospective_ledger")
EXCLUDED_DOCS = {"QA-2026-11-24.md", "qa-audit-2026-11-24.json"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Repository:
    def __init__(self, root):
        self.root = root

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root)

    def paths(self, ref, prefix):
        args = ("ls-tree", "-r", "--name-only", ref)
        return self.git(*args, *([prefix] if prefix else [])).decode("utf-8").splitlines()

    def read(self, ref, path):
        return self.git("show", f"{ref}:{path}")


def selected_sources(repo):
    """Every new ML module/command/test is included, without whole existing CRM files."""
    result = {}
    for ref in (ML, OFFLINE):  # Offline fixes take precedence for shared pure components.
        for prefix in ("app/ml", "scripts/ml", "tests"):
            for path in repo.paths(ref, prefix):
                if path.endswith(".py") and (prefix != "tests" or path.startswith("tests/test_ml_")):
                    result[path] = ref
    for path in [*(f"app/services/{name}.py" for name in SERVICES),
                 *(f"app/models/{name}.py" for name in MODELS), "app/api/v1/routes/ml.py",
                 "frontend/.env.example", *(f"frontend/src/features/recovery/{name}" for name in (
                     "RecoveryPilot.tsx", "RecoveryPilot.test.tsx", "pilotContract.ts", "recoveryPilot.css"))]:
        result[path] = ML
    for name in ("requirements-ml.lock", "requirements-extract.lock", "requirements-offline.lock"):
        result[name] = OFFLINE
    result["docs/planning/ml-offline/GUIA-SOCIO.md"] = OFFLINE
    return result


def assemble(repo, *, training_zip, readme, tools, builder):
    if digest(training_zip) != TRAINING_SHA:
        raise ValueError("ZIP de entrenamiento distinto del ya verificado")
    payload, inventory, targets = {}, {}, {}
    baseline = set(repo.paths(BASE, ""))

    def add(name, data, *, role, original=None, ref=None):
        if name in payload or name.startswith("/") or ".." in Path(name).parts:
            raise ValueError("Ruta de entrega duplicada o invalida")
        payload[name] = data
        inventory[name] = {"sha256": digest(data), "bytes": len(data), "role": role,
                           "original_path": original, "source_revision": ref}

    def target(path, expected_new):
        targets[path] = {"expected_new": expected_new, "base_sha256": digest(repo.read(BASE, path)) if path in baseline else None}

    for path, ref in sorted(selected_sources(repo).items()):
        if path.startswith(("tests/", "scripts/ml/tests/")) or ".test." in path:
            name, role = "integracion/pruebas/"+path+".reference", "test_reference_not_autorun"
        elif path in baseline:
            # A newer target may already have this file; never silently ship an old replacement.
            name, role = "integracion/referencias/"+path+".reference", "existing_reference_do_not_replace"
        else:
            name, role = "integracion/archivos-nuevos/"+path, "new_source_review_before_copy"
        add(name, repo.read(ref, path), role=role, original=path, ref=ref)
        target(path, path not in baseline)
    for path in SHARED:
        target(path, False)
    # Source migration bodies are immutable references; never place them under active alembic/versions.
    for name in MIGRATIONS:
        path = f"alembic/versions/{name}.py"
        add("integracion/migraciones-a-reconciliar/local/"+Path(path).name+".reference", repo.read(ML, path),
            role="migration_reference_never_apply_verbatim", original=path, ref=ML)
    for path in repo.paths(BASE, "alembic/versions"):
        if path.endswith(".py") and Path(path).name.startswith(("20261117_0082", "20261118_0083", "20261119_0084", "20261120_0085")):
            add("integracion/migraciones-a-reconciliar/master/"+Path(path).name+".reference", repo.read(BASE, path),
                role="baseline_migration_reference", original=path, ref=BASE)
    for index, ref in enumerate(STAGES, 1):
        patch = repo.git("diff", "--binary", f"{ref}^", ref, "--", *SHARED)
        if not patch:
            raise ValueError("Etapa de integracion sin delta esperado")
        add(f"integracion/parches/{index:02d}-{ref}.patch", patch, role="shared_files_patch_review_required", ref=ref)
    for path in repo.paths(ML, "docs/planning/ml-rechazos"):
        if path.endswith(".md") and Path(path).name not in EXCLUDED_DOCS:
            add("historial/"+path, repo.read(ML, path), role="historical_document_not_current_runbook", original=path, ref=ML)
    path = "docs/decisions/ADR-002-motor-rechazos-asistido.md"
    add("historial/"+path, repo.read(ML, path), role="proposed_decision_not_accepted", original=path, ref=ML)
    add("ENTRENAMIENTO/synkmetrix-ml-offline.zip", training_zip, role="verified_standalone_training_distribution", ref=OFFLINE)
    add("ENTRENAMIENTO/synkmetrix-ml-offline.sha256", (TRAINING_SHA+"  synkmetrix-ml-offline.zip\n").encode("ascii"), role="checksum")
    add("README.md", readme, role="current_handoff_instructions")
    add("verificar_entrega.py", tools, role="stdlib_readonly_verifier")
    add("herramientas/build_full_handoff.py.reference", builder, role="builder_source_reference")
    add("integracion/destino-base.json", json.dumps({"base_revision": BASE, "targets": targets}, sort_keys=True, indent=2).encode("utf-8"), role="target_code_fingerprints_no_configuration_values")
    manifest = {"version": "synkmetrix-full-ml-handoff-v1", "base_revision": BASE, "ml_revision": ML,
                "offline_revision": OFFLINE, "files": inventory, "automatic_apply": False,
                "models_trained": False, "production_inference_ready": False,
                "excluded": ["personal skills", "actual env/secrets", "dedicated local QA audit report/JSON and logs", "private data/snapshots/keys",
                             "model weights", "old full CRM files", "applied migration rewriting"]}
    payload["ENTREGA.json"] = json.dumps(manifest, sort_keys=True, indent=2).encode("utf-8")
    return payload, manifest


def zip_bytes(payload):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(payload.items()):
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            # The nested training ZIP is already compressed.
            info.compress_type = zipfile.ZIP_STORED if name.endswith(".zip") else zipfile.ZIP_DEFLATED
            info.external_attr = 0o100600 << 16
            archive.writestr(info, data)
    return stream.getvalue()


def from_versioned_tree(root, *, training_zip=None):
    """A normal single-branch clone is sufficient: no old Git objects or local ZIP required."""
    from scripts.ml.verify_full_handoff import verify

    tree = root / "ml-integration"
    verified = verify(tree)
    manifest = dict(verified, files={name: dict(entry) for name, entry in verified["files"].items()})
    payload = {name: (tree/name).read_bytes() for name in manifest["files"]}
    readme = (root/"ML-HANDOFF.md").read_bytes()
    payload["README.md"] = readme
    manifest["files"]["README.md"] = {"sha256": digest(readme), "bytes": len(readme), "role": "current_clone_instructions"}
    if training_zip is not None:
        if digest(training_zip) != TRAINING_SHA:
            raise ValueError("ZIP de entrenamiento distinto del verificado")
        name = "ENTRENAMIENTO/synkmetrix-ml-offline.zip"
        payload[name] = training_zip
        manifest["files"][name] = {"sha256": digest(training_zip), "bytes": len(training_zip), "role": "optional_verified_training_archive"}
    manifest["training_archive_included"] = training_zip is not None
    manifest["distribution"] = "self-contained-versioned-source"
    return payload, manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description="Traspaso completo de desarrollo ML; no aplica ni ejecuta integraciones")
    parser.add_argument("--training-zip", type=Path, help="Opcional: no se necesita para un clon de codigo completo")
    parser.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args(argv)
    destination = args.destination.resolve()
    if not destination.is_relative_to((ROOT/".local").resolve()) or destination.suffix != ".zip":
        raise ValueError("Destino nuevo .zip dentro de .local requerido")
    if destination.exists() or destination.with_suffix(".sha256").exists():
        raise FileExistsError("No sobrescribir entregas")
    repo = Repository(ROOT)
    if repo.git("status", "--porcelain", "--untracked-files=normal").strip():
        raise ValueError("Confirme el codigo del traspaso antes de empaquetar")
    payload, manifest = from_versioned_tree(ROOT, training_zip=args.training_zip.read_bytes() if args.training_zip else None)
    manifest["handoff_builder_revision"] = repo.git("rev-parse", "HEAD").decode("ascii").strip()
    payload["ENTREGA.json"] = json.dumps(manifest, sort_keys=True, indent=2).encode("utf-8")
    data = zip_bytes(payload)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("xb") as stream:
        stream.write(data)
    with destination.with_suffix(".sha256").open("x", encoding="ascii") as stream:
        stream.write(digest(data)+"  "+destination.name+"\n")
    print(f"Entrega de desarrollo creada: {len(manifest['files'])} archivos, sin integracion automatica")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
