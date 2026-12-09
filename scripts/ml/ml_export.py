"""ML-PRIV-01: operación de la exportación ML. Requiere ficha aprobada para usarse contra una base real.

Subcomandos:

- `set-key`: carga la clave HMAC en `ml_export_private.hmac_key` desde la variable de proceso
  `ML_EXPORT_HMAC_KEY` (hex, al menos 32 bytes). Se conecta con `DATABASE_URL` (dueño del esquema). No reemplaza
  una clave existente salvo con `--rotate` (rotar cambia todos los seudónimos). Nunca imprime la clave ni la URL.
- `export --out archivo.csv`: lee la vista con `ML_EXPORT_DATABASE_URL` (rol `ml_export_reader`) y escribe el CSV.

Ejemplo: `python -m scripts.ml.ml_export export --out C:/ruta/fuera/del/repo/rechazos.csv`
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from app.ml.export_reader import ExportGuardError, export_csv

KEY_ENV = "ML_EXPORT_HMAC_KEY"


def set_key(rotate: bool) -> int:
    import psycopg

    raw_key = os.environ.get(KEY_ENV, "")
    try:
        key = bytes.fromhex(raw_key)
    except ValueError:
        print(f"{KEY_ENV} debe ser hexadecimal.", file=sys.stderr)
        return 2
    if len(key) < 32:
        print(f"{KEY_ENV} debe tener al menos 32 bytes (64 caracteres hex).", file=sys.stderr)
        return 2
    url = os.environ.get("DATABASE_URL", "").replace("postgresql+psycopg://", "postgresql://", 1)
    if not url:
        print("Falta DATABASE_URL.", file=sys.stderr)
        return 2
    conflict = "DO UPDATE SET key = EXCLUDED.key, created_at = now()" if rotate else "DO NOTHING"
    with psycopg.connect(url) as conn, conn.cursor() as cur:
        cur.execute(f"INSERT INTO ml_export_private.hmac_key (id, key) VALUES (1, %s) ON CONFLICT (id) {conflict}", (key,))
        changed = cur.rowcount
    print("Clave cargada." if changed else "Ya había una clave; no se cambió (usa --rotate para rotarla).")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    key = sub.add_parser("set-key")
    key.add_argument("--rotate", action="store_true")
    exp = sub.add_parser("export")
    exp.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "set-key":
        return set_key(args.rotate)
    try:
        rows = export_csv(args.out)
    except ExportGuardError as exc:
        print(f"Exportación bloqueada: {exc}", file=sys.stderr)
        return 3
    print(f"{rows} filas exportadas.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
