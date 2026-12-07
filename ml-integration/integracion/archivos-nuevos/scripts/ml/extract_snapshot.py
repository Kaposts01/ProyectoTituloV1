"""Explicit reviewed extraction, independent of ORM, dotenv, API and migrations."""

import argparse
import hashlib
import os
import subprocess
import sys
from pathlib import Path

from app.ml.dataset_export import canonical_json
from app.ml.evaluation_signing import seal, unseal
from app.ml.export_files import (
    load_key,
    read_private_file,
    require_new_private_destination,
    write_private_document,
)
from app.ml.export_snapshot import parse_json
from app.ml.extraction import (
    VERSION,
    fingerprint,
    instant,
    queries,
    review_template,
    reviewed_snapshot,
)

ROOT = Path(__file__).resolve().parents[2]


def clean_revision():
    if subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=normal"], cwd=ROOT):
        raise ValueError("Codigo no confirmado")
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT).decode("ascii").strip()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Extractor revisable: SQL visible; conexion solo con --execute-read")
    sub = parser.add_subparsers(dest="command", required=True)
    show = sub.add_parser("show-sql")
    show.add_argument("--task", choices=("p1", "p2"), required=True)
    collect_parser = sub.add_parser("collect")
    collect_parser.add_argument("--task", choices=("p1", "p2"), required=True)
    collect_parser.add_argument("--source", action="append", required=True)
    collect_parser.add_argument("--as-of", required=True)
    collect_parser.add_argument("--maximum", type=int, default=10_000)
    collect_parser.add_argument("--expected-database", required=True)
    collect_parser.add_argument("--execute-read", action="store_true")
    collect_parser.add_argument("--approval-reference", required=True)
    for name in ("review-template", "prepare"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--candidate", required=True)
        if name == "prepare":
            cmd.add_argument("--review", required=True)
    for name in ("collect", "review-template", "prepare"):
        cmd = sub.choices[name]
        cmd.add_argument("--destination", required=True)
        cmd.add_argument("--key-file", default="keys/export.key")
    args = parser.parse_args(argv)
    try:
        if args.command == "show-sql":
            print("\n\n".join(queries(args.task)))
            return 0
        if args.command == "collect" and not args.execute_read:
            raise ValueError("Lectura no autorizada explicitamente")
        if subprocess.run(["git", "check-ignore", "-q", "--", ".local/ml-private/"], cwd=ROOT, check=False).returncode:
            raise ValueError("Almacenamiento no excluido de Git")
        root = ROOT / ".local/ml-private"
        secret = load_key(root, args.key_file)
        require_new_private_destination(root, args.destination)

        def read(name):
            return read_private_file(root, name, max_bytes=32*1024*1024)

        if args.command == "collect":
            revision = clean_revision()
            approval = read(args.approval_reference)
            if not approval.strip():
                raise ValueError("Aprobacion de lectura requerida")
            import psycopg

            from app.ml.extraction_db import collect

            try:
                rows = collect(args.task, connection_url=os.environ.get("ML_EXTRACT_DATABASE_URL", ""),
                               expected_database=args.expected_database, sources=args.source,
                               as_of=args.as_of, maximum=args.maximum)
            except psycopg.Error:
                raise ValueError("Driver rechazo la lectura; no registrar su mensaje") from None
            value = {"version": VERSION, "task": args.task, "as_of": instant(args.as_of).isoformat(),
                     "sources": sorted(args.source), "rows": rows, "query_sha256": fingerprint(queries(args.task)),
                     "code_revision": revision, "approval_sha256": hashlib.sha256(approval).hexdigest(),
                     "labels_inferred": False, "database_write": False}
            write_private_document(root, args.destination, seal(value, secret=secret, domain="candidate-collection-v1", id_field="candidate_id"))
        else:
            candidate = unseal(read(args.candidate), secret=secret, domain="candidate-collection-v1", id_field="candidate_id")
            if candidate["version"] != VERSION or candidate["query_sha256"] != fingerprint(queries(candidate["task"])):
                raise ValueError("Version de extraccion incompatible")
            if args.command == "review-template":
                write_private_document(root, args.destination, canonical_json(review_template(candidate)))
            else:
                revision = clean_revision()
                data, accounting = reviewed_snapshot(candidate, parse_json(read(args.review)), code_revision=revision,
                                                     dependencies_sha256=hashlib.sha256((ROOT / "requirements.lock").read_bytes()).hexdigest())
                proof_path = args.destination+".proof.json"
                require_new_private_destination(root, proof_path)
                write_private_document(root, args.destination, data)
                write_private_document(root, proof_path, seal(accounting | {"snapshot_sha256": hashlib.sha256(data).hexdigest()},
                                                             secret=secret, domain="snapshot-review-v1", id_field="review_id"))
        print("Operacion completada en almacenamiento privado; no se entreno ni activo el CRM")
        return 0
    except (ValueError, OSError, TypeError, KeyError, AttributeError, ImportError, subprocess.SubprocessError):
        # Driver/SQL exceptions may contain connection details or row values: never print them.
        print("Extraccion no completada. Revise autorizacion, copia/rol de lectura, esquema, limites y revision de evidencia. No publique datos privados.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
