"""Build source+wheels release only after committing reviewed code. Never trains."""

import argparse
import hashlib
import subprocess
from pathlib import Path

from app.ml.offline_release import archive

ROOT = Path(__file__).resolve().parents[2]


def main(argv=None):
    parser = argparse.ArgumentParser(description="ZIP offline por allowlist, sin datos/skills/configuracion CRM")
    parser.add_argument("--wheelhouse", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args(argv)
    if subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=normal"], cwd=ROOT):
        raise ValueError("Confirme el codigo antes de empaquetar")
    destination = args.destination.resolve()
    if not destination.is_relative_to((ROOT/".local").resolve()) or destination.suffix != ".zip":
        raise ValueError("Destino ZIP nuevo dentro de .local requerido")
    if destination.exists() or destination.with_suffix(".sha256").exists():
        raise FileExistsError("No sobrescribir una entrega")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT).decode("ascii").strip()
    data, manifest = archive(ROOT, args.wheelhouse.resolve(), source_revision=revision)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("xb") as stream:
        stream.write(data)
    with destination.with_suffix(".sha256").open("x", encoding="ascii") as stream:
        stream.write(hashlib.sha256(data).hexdigest()+"  "+destination.name+"\n")
    print(f"Entrega creada: {destination.name}; {len(manifest['files'])} archivos; sin entrenamiento")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
