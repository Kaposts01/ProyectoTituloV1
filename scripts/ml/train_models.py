"""ML-15 offline runner. Actual execution requires reviewed-real and explicit consent."""

import argparse
import hashlib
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
from app.ml.model_evaluation import load_input
from app.ml.pipelines import TASKS, environment
from app.ml.training import (
    execute,
    preflight,
    release_test,
    reserve_attempt,
    verified_run,
)
from app.ml.training_limits import run_limited
from app.ml.training_runtime import check_environment
from scripts.ml.evaluate_models import read_record
from scripts.ml.export_dataset import source_fingerprint

ROOT = Path(__file__).resolve().parents[2]


def provenance():
    source = hashlib.sha256(source_fingerprint(ROOT).encode("ascii") + Path(__file__).read_bytes()
                            + (ROOT / "requirements-ml.lock").read_bytes()).hexdigest()
    revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, check=True, timeout=10).stdout.decode("ascii").strip()
    return {"source_sha256": source, "revision": revision, "environment": environment()}


def authorize(context, *, execute_requested, allow_real, approval):
    if not execute_requested or not allow_real or context.manifest["purpose"] != "reviewed-real" or not approval.strip():
        raise ValueError("Requiere --execute, --allow-reviewed-real, paquete real revisado y aprobacion privada")
    dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=normal"], cwd=ROOT,
                           capture_output=True, check=True, timeout=10).stdout
    if dirty:
        raise ValueError("Confirma los cambios del proyecto antes de ejecutar datos reales")
    check_environment()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Entrenamiento offline explicito; nunca conecta a una base")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("preflight", "run", "release-test", "verify"):
        command = commands.add_parser(name)
        for option in ("bundle", "plan", "protocol", "criteria"):
            command.add_argument(f"--{option}", required=True)
        command.add_argument("--key-file", default="keys/export.key")
        if name in {"preflight", "run"}:
            command.add_argument("--candidate", choices=tuple(TASKS), required=True)
        if name in {"run", "release-test"}:
            command.add_argument("--destination", required=True)
        if name == "run":
            command.add_argument("--execute", action="store_true")
            command.add_argument("--allow-reviewed-real", action="store_true")
            command.add_argument("--approval-reference", required=True)
            command.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
        if name in {"release-test", "verify"}:
            command.add_argument("--run", required=True)
        if name == "release-test":
            command.add_argument("--freeze", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "run" and args.worker and sys.stdin.buffer.readline(16) != b"RUN\n":
            raise ValueError("Worker requiere apertura controlada")
        ignored = subprocess.run(["git", "check-ignore", "-q", "--", ".local/ml-private/"], cwd=ROOT,
                                 capture_output=True, check=False, timeout=10)
        if ignored.returncode:
            raise ValueError("Almacenamiento no excluido de Git")
        root = ROOT / ".local/ml-private"
        secret = load_key(root, args.key_file)

        def read(path, maximum=32*1024*1024):
            return read_private_file(root, path, max_bytes=maximum)

        context = load_input(root, args.bundle, secret=secret, plan_data=read(args.plan),
                             protocol_data=read(args.protocol, 64_000), criteria_data=read(args.criteria, 64_000))
        current = provenance()
        if args.command == "preflight":
            report = preflight(context, args.candidate)
            report["installed_packages"] = current["environment"]["packages"]
            print(canonical_json(report).decode("utf-8"))
        elif args.command == "verify":
            verified_run(context, args.run)
        elif args.command == "release-test":
            require_new_private_destination(root, args.destination)
            frozen = read_record(root, args.freeze, secret=secret, kind="freeze")
            release_test(context, args.run, frozen, destination=args.destination, provenance=current)
        else:
            approval = read(args.approval_reference, 64_000)
            authorize(context, execute_requested=args.execute, allow_real=args.allow_reviewed_real, approval=approval)
            preflight(context, args.candidate)
            request = {"package_id": context.plan["package_id"], "plan_id": context.plan["plan_id"],
                       "candidate_id": args.candidate, "destination": args.destination, "provenance": current,
                       "approval_sha256": hashlib.sha256(approval).hexdigest()}
            if args.worker:
                expected = unseal(read(f"{args.destination}/request.json"), secret=secret,
                                  domain="training-request-v1", id_field="request_id")
                if any(expected.get(k) != v for k, v in request.items()):
                    raise ValueError("Solicitud cambio")
                write_private_document(root, f"{args.destination}/started.json", canonical_json({"started": True}))
                from threadpoolctl import threadpool_limits

                from app.ml.training_runtime import ScientificRuntime

                with threadpool_limits(limits=context.plan["future_runner_limits"]["max_threads"]):
                    execute(context, args.candidate, runtime=ScientificRuntime(), destination=args.destination,
                            provenance=current, approval_sha256=request["approval_sha256"])
            else:
                require_new_private_destination(root, args.destination)
                request["attempt"] = reserve_attempt(context, args.candidate)
                write_private_document(root, f"{args.destination}/request.json", seal(
                    request, secret=secret, domain="training-request-v1", id_field="request_id"))
                command = [sys.executable, "-m", "scripts.ml.train_models", *(argv if argv is not None else sys.argv[1:]), "--worker"]
                run_limited(command, cwd=ROOT, limits=context.plan["future_runner_limits"])
                verified_run(context, args.destination)
        print("Comando completado; sin activacion ni cambios en base de datos")
        return 0
    except (ValueError, OSError, KeyError, TypeError, ImportError, subprocess.SubprocessError):
        print("No completado: revisa contrato, autorizacion, entorno, integridad y limites. No se muestran datos privados.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
