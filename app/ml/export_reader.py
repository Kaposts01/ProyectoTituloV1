"""ML-PRIV-01: lector del dataset de rechazos para entrenar, SOLO a través de `ml_export.rejection_events`.

El modelo nunca ve tablas del CRM: se conecta con el rol `ml_export_reader`, que solo puede leer la vista
(migraciones 20261209_0086 y 0087). La vista entrega ids seudónimos (HMAC con una clave que el modelo no tiene), la
glosa como HMAC y, solo si es común a 10 clientes o más, como plantilla normalizada (sin cifras ni correos), fechas
al día y el monto por tramos; nada de RUT, nombre, correo, teléfono, tarjeta, glosa cruda, ids externos ni payloads.

Conexión: `ML_EXPORT_DATABASE_URL` (variable de proceso; host, puerto y base configurables, nunca fijos en el
código). La URL no se imprime nunca. Antes de leer, el lector comprueba que la sesión:

1. no es superusuario ni puede saltarse RLS;
2. no puede leer NINGUNA tabla de `public` ni la clave en `ml_export_private`;
3. usa transacciones de solo lectura (`connect` las fija).

Si algo falla, no lee nada. Sin dependencias de la app (no importa config ni la sesión del CRM).
"""

from __future__ import annotations

import csv
import os
from collections.abc import Iterator, Sequence
from pathlib import Path

URL_ENV = "ML_EXPORT_DATABASE_URL"
VIEW = "ml_export.rejection_events"

EXPORT_COLUMNS: tuple[str, ...] = (
    "event_pseudo_id",
    "episode_pseudo_id",
    "subscription_pseudo_id",
    "client_pseudo_id",
    "channel",
    "source",
    "evidence_origin",
    "rejection_code",
    "reason_hmac",
    "has_reason",
    "rejected_on",
    "due_on",
    "days_from_due",
    "amount_band",
    "currency",
    "attempt_number",
    "outcome_observable",
    "recovered_30d",
    "export_version",
    "reason_template",
    "reason_suppressed",
)

# Fragmentos que nunca pueden aparecer en un nombre de columna exportado.
FORBIDDEN_COLUMN_FRAGMENTS: tuple[str, ...] = (
    "rut", "social_id", "name", "nombre", "email", "correo", "phone", "telefono", "card", "tarjeta", "last4",
    "pan", "cvv", "payload", "raw", "external_id", "reason_text", "glosa", "address", "direccion",
)


class ExportGuardError(RuntimeError):
    """La conexión no cumple las garantías de privacidad; no se leyó nada."""


def check_columns(columns: Sequence[str]) -> None:
    """La vista debe tener exactamente el contrato y ninguna columna con nombre sensible."""
    names = tuple(columns)
    for name in names:
        lowered = name.lower()
        if lowered in {"has_reason", "reason_hmac", "reason_template", "reason_suppressed"}:
            continue
        if any(fragment in lowered for fragment in FORBIDDEN_COLUMN_FRAGMENTS):
            raise ExportGuardError(f"Columna no permitida en la exportación: {name}")
    if names != EXPORT_COLUMNS:
        raise ExportGuardError("Las columnas de la vista no calzan con el contrato ml-export-v2.")


_GUARD_SQL = """
SELECT r.rolsuper, r.rolbypassrls,
       (SELECT count(*) FROM pg_catalog.pg_class c
          JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname IN ('public', 'ml_export_private') AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
           AND has_table_privilege(current_user, c.oid, 'SELECT,INSERT,UPDATE,DELETE')) AS readable_tables,
       has_schema_privilege(current_user, 'ml_export_private', 'USAGE') AS private_usage,
       has_table_privilege(current_user, 'ml_export.rejection_events', 'SELECT') AS view_select
  FROM pg_catalog.pg_roles r
 WHERE r.rolname = current_user
"""


def check_session(conn) -> None:
    """`conn` es una conexión psycopg abierta. Lanza ExportGuardError si el rol ve más que la vista."""
    with conn.cursor() as cur:
        cur.execute(_GUARD_SQL)
        row = cur.fetchone()
    if row is None:
        raise ExportGuardError("No se pudo identificar el rol de la sesión.")
    superuser, bypass_rls, readable_tables, private_usage, view_select = row
    if superuser or bypass_rls:
        raise ExportGuardError("El rol es superusuario o salta RLS: usa ml_export_reader.")
    if readable_tables:
        raise ExportGuardError(f"El rol puede leer {readable_tables} tabla(s) base: solo debe ver la vista.")
    if private_usage:
        raise ExportGuardError("El rol tiene acceso al esquema de la clave HMAC.")
    if not view_select:
        raise ExportGuardError("El rol no puede leer ml_export.rejection_events.")


def iter_events(conn, batch_size: int = 5000) -> Iterator[dict]:
    """Recorre la vista con las columnas del contrato, después de las guardas."""
    check_session(conn)
    with conn.cursor() as cur:
        cur.execute(f"SELECT {', '.join(EXPORT_COLUMNS)} FROM {VIEW} ORDER BY rejected_on NULLS LAST, event_pseudo_id")
        check_columns([d.name for d in cur.description])
        while rows := cur.fetchmany(batch_size):
            for row in rows:
                yield dict(zip(EXPORT_COLUMNS, row, strict=True))


def connect(url: str | None = None):
    """Abre la conexión desde `ML_EXPORT_DATABASE_URL` (o la URL dada); nunca la imprime."""
    import psycopg  # import diferido: el módulo se puede importar sin driver

    raw = url or os.environ.get(URL_ENV)
    if not raw:
        raise ExportGuardError(f"Falta {URL_ENV} (URL del rol ml_export_reader).")
    raw = raw.replace("postgresql+psycopg://", "postgresql://", 1)
    conn = psycopg.connect(raw, autocommit=False)
    conn.read_only = True  # toda transacción de esta conexión es de solo lectura
    return conn


def export_csv(out_path: Path, url: str | None = None) -> int:
    """Escribe la vista a CSV y devuelve la cantidad de filas. No escribe nada si fallan las guardas."""
    out_path = Path(out_path)
    with connect(url) as conn:
        rows = iter_events(conn)
        first = next(rows, None)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        count = 0
        with out_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=EXPORT_COLUMNS)
            writer.writeheader()
            if first is not None:
                writer.writerow(first)
                count = 1
            for row in rows:
                writer.writerow(row)
                count += 1
        conn.rollback()
    return count
