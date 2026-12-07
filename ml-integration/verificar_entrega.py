"""Read-only package/target verifier; never imports the handed-off application."""

import argparse
import hashlib
import json
import os
import stat
from pathlib import Path


def safe_file(root, name):
    parts = name.split("/")
    if (not parts or any(not p or p in {".", ".."} or ":" in p or "\\" in p for p in parts)
            or any(p.lower().startswith(".env") and p.lower() != ".env.example" for p in parts)):
        raise ValueError("Ruta no admitida")
    path = root.joinpath(*parts)
    for candidate in (path, *path.parents):
        if candidate == root.parent:
            break
        if candidate.exists():
            info = candidate.lstat()
            if candidate.is_symlink() or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError("No seguir enlaces")
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("Fuera de la carpeta autorizada")
    return path


def verify(root):
    manifest = json.loads(safe_file(root, "ENTREGA.json").read_text(encoding="utf-8"))
    if manifest["version"] != "synkmetrix-full-ml-handoff-v1":
        raise ValueError("Version no admitida")
    actual = set()
    for directory, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in names:
            relative = (Path(directory)/name).relative_to(root).as_posix()
            safe_file(root, relative)
            actual.add(relative)
    if actual != set(manifest["files"]) | {"ENTREGA.json"}:
        raise ValueError("Inventario alterado; verificar antes de extraer el ZIP interno")
    for name, entry in manifest["files"].items():
        data = safe_file(root, name).read_bytes()
        if len(data) != entry["bytes"] or hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise ValueError("Entrega alterada")
    return manifest


def inspect_target(root, repo):
    verify(root)
    specification = json.loads(safe_file(root, "integracion/destino-base.json").read_text(encoding="utf-8"))
    outcomes = []
    for name, record in sorted(specification["targets"].items()):
        path = safe_file(repo, name)
        if not path.exists():
            state = "new-target" if record["expected_new"] else "missing-base-file"
        else:
            data = path.read_bytes().replace(b"\r\n", b"\n")
            state = "matches-reference" if hashlib.sha256(data).hexdigest() == record["base_sha256"] else "review-required"
        outcomes.append({"path": name, "status": state})
    return outcomes


def main(argv=None):
    parser = argparse.ArgumentParser(description="Verificar archivos y comparar destino; solo lectura, sin imports del CRM")
    parser.add_argument("--package", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--repo", type=Path, help="Carpeta del CRM a comparar; nunca lee .env ni abre bases")
    args = parser.parse_args(argv)
    root = args.package.resolve()
    manifest = verify(root)
    print(f"Integridad verificada: {len(manifest['files'])} archivos; esto no aprueba integracion operativa")
    if args.repo:
        results = inspect_target(root, args.repo.resolve())
        print(json.dumps(results, indent=2))
        return 3 if any(r["status"] in {"review-required", "missing-base-file"} for r in results) else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
