"""Stdlib-only verifier. Git initialization is local and never migrates or trains."""

import argparse
import hashlib
import json
import os
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def verify(root):
    manifest = json.loads((root/"RELEASE.json").read_text(encoding="utf-8"))
    if manifest["version"] != "synkmetrix-ml-offline-v1":
        raise ValueError("Version no admitida")
    expected = set(manifest["files"]) | {"RELEASE.json"}
    actual = set()
    for directory, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d != "__pycache__" and not
                   (Path(directory) == root and d in {".git", ".local", ".pytest_cache"})]
        for name in [*dirs, *names]:
            path = Path(directory)/name
            relative = path.relative_to(root).as_posix()
            info = path.lstat()
            if path.is_symlink() or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError("Enlaces no permitidos")
            if path.is_file() and not name.endswith(".pyc"):
                actual.add(relative)
    if actual != expected:
        raise ValueError("Inventario alterado; no copiarlo encima del CRM")
    for name, evidence in manifest["files"].items():
        if name.startswith("/") or ".." in Path(name).parts or "\\" in name:
            raise ValueError("Ruta invalida")
        data = (root/name).read_bytes()
        if len(data) != evidence["bytes"] or hashlib.sha256(data).hexdigest() != evidence["sha256"]:
            raise ValueError("Archivo alterado")
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description="Verificar entrega; --init-git solo crea historial local sin remoto")
    parser.add_argument("--init-git", action="store_true")
    args = parser.parse_args(argv)
    verify(ROOT)
    if args.init_git:
        if (ROOT/".git").exists():
            raise ValueError("La entrega ya tiene Git; no reinitializar un historial existente")
        result = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=ROOT, capture_output=True)
        if result.returncode == 0 and Path(result.stdout.decode("utf-8").strip()).resolve() == ROOT.resolve():
            raise ValueError("No inicializar sobre un repositorio existente")
        # A home directory may itself be tracked. Exact release inventory above ensures
        # this is a new package, then git init creates its own nested repository only.
        subprocess.run(["git", "init", "--initial-branch=offline"], cwd=ROOT, check=True, capture_output=True)
        subprocess.run(["git", "config", "core.autocrlf", "false"], cwd=ROOT, check=True)
        subprocess.run(["git", "add", "--", *sorted(verify(ROOT)["files"]), "RELEASE.json"], cwd=ROOT, check=True)
        subprocess.run(["git", "-c", "user.name=Offline ML custodian", "-c", "user.email=offline@example.invalid",
                        "-c", "commit.gpgsign=false", "commit", "-m", "Verified offline ML release"], cwd=ROOT, check=True, capture_output=True)
    print("Entrega verificada; ningun dato extraido, modelo entrenado o remoto configurado")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
