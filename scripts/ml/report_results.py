"""Small shareable allowlist from signed ML-07 reports. Never reads training rows."""

import argparse
import sys
from pathlib import Path

from app.ml.dataset_export import canonical_json
from app.ml.evaluation_signing import unseal
from app.ml.export_files import load_key, read_private_file, write_private_document

ROOT = Path(__file__).resolve().parents[2]


def summary(report):
    if report.get("version") != "frozen-evaluation-v1" or report.get("phase") not in {"selection", "test"}:
        raise ValueError("Informe ML-07 requerido")
    # No individual predictions, per-channel cells, IDs of people, input paths or free-text findings.
    return {"version": "shareable-ml-status-v1", "phase": report["phase"],
            "package_id": report["package_id"], "plan_id": report["plan_id"], "report_id": report["report_id"],
            "candidate_ids": sorted(report["candidates"]), "activation_authorized": False,
            "metrics_shared": False, "next_step": "review-private-metrics-with-custodian"}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Resumen de estado; metricas detalladas requieren revision privada")
    parser.add_argument("--report", required=True)
    parser.add_argument("--destination", required=True)
    parser.add_argument("--key-file", default="keys/export.key")
    args = parser.parse_args(argv)
    try:
        root = ROOT / ".local/ml-private"
        report = unseal(read_private_file(root, args.report, max_bytes=32*1024*1024), secret=load_key(root, args.key_file),
                        domain="evaluation-report-v1", id_field="report_id")
        write_private_document(root, args.destination, canonical_json(summary(report)))
        print("Resumen privado guardado; revisar antes de compartir")
        return 0
    except (ValueError, OSError, KeyError, TypeError):
        print("Resumen no completado; revise firma, contrato y destino privado", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
