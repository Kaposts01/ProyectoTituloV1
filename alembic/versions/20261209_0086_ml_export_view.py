"""ML-PRIV-01: vista de exportación para el modelo de rechazos y rol de solo lectura que solo ve esa vista.

Crea:

- `ml_export_private.hmac_key`: tabla de una fila con la clave HMAC. La clave NO viene en la migración: la carga
  un operador con `python -m scripts.ml.ml_export set-key` desde una variable de proceso. Sin clave, la vista devuelve
  cero filas (falla cerrado). El rol lector no tiene acceso a este esquema.
- `ml_export.rejection_events`: una fila por rechazo de los cuatro canales (VirtualPOS, Toku, Payku y TCH), unida
  desde `core_payments.rejection_*`, `core_charges.latest_rejection_*` (rechazos sin pago asociado) y
  `payment_rejection_details` (glosas capturadas que el ETL aún no proyectó). Solo expone canal, código, HMAC de la
  glosa, fechas (día), tramo de monto, número de intento, resultado a 30 días e ids seudónimos (HMAC). Nunca RUT,
  nombre, correo, teléfono, tarjeta, glosa cruda, ids externos ni payloads.
- Rol `ml_export_reader` (NOLOGIN): USAGE en `ml_export` y SELECT solo sobre la vista. La vista corre con los
  permisos de su dueño (no es `security_invoker`), así que el rol lee la vista sin poder leer las tablas base.
  Darle LOGIN y contraseña es un paso manual del operador, fuera del repositorio.

Aplicarla en la base real requiere ficha aprobada (Bandeja) y confirmación en el chat.

`downgrade` borra la vista, los dos esquemas (la clave se pierde: los seudónimos cambian si se vuelve a crear) y
los permisos del rol en esta base; el rol se elimina solo si no tiene permisos en otra base del servidor.

Revision ID: 20261209_0086
Revises: 20261120_0085
Create Date: 2026-12-09 10:00:00
"""

from alembic import op

revision = "20261209_0086"
down_revision = "20261120_0085"
branch_labels = None
depends_on = None

READER_ROLE = "ml_export_reader"

# Estados en minúsculas. Pagado: el mismo conjunto que usa el CRM para «cobrado» (staging._PAID_STATUSES_GEN).
PAID_STATUSES = ("pagado", "pago", "aceptado", "aceptada", "accepted", "paid", "success", "aprobado", "aprobada",
                 "cobrado", "cobrada")
REJECTED_STATUSES = ("rechazado", "rechazada", "rejected", "failed", "failure", "declined", "error")


def _sql_list(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _view_sql(crypto_schema: str) -> str:
    hmac = f'"{crypto_schema}".hmac'
    paid = _sql_list(PAID_STATUSES)
    rejected = _sql_list(REJECTED_STATUSES)

    def pseudo(expr: str, kind: str) -> str:
        # HMAC-SHA256 con la clave privada; el prefijo separa los espacios de ids (un cobro y un pago nunca chocan).
        return f"CASE WHEN {expr} IS NULL THEN NULL ELSE encode({hmac}(convert_to('{kind}:' || ({expr})::text, 'UTF8'), k.key, 'sha256'), 'hex') END"

    return f"""
CREATE OR REPLACE VIEW ml_export.rejection_events AS
WITH k AS (
    SELECT key FROM ml_export_private.hmac_key WHERE id = 1
),
events AS (
    -- 1) Rechazos proyectados en pagos (los cuatro canales).
    SELECT 'payment'::text AS evidence_origin, p.id::text AS event_key, p.source,
           p.charge_id, p.subscription_id,
           NULLIF(btrim(p.rejection_code), '') AS code, NULLIF(btrim(p.rejection_reason), '') AS reason,
           coalesce(p.rejection_reported_at, p.occurred_at) AS rejected_at,
           coalesce(p.amount, c.amount) AS amount, coalesce(p.currency, c.currency) AS currency,
           c.due_at
      FROM public.core_payments p
      LEFT JOIN public.core_charges c ON c.id = p.charge_id
     WHERE NULLIF(btrim(p.rejection_code), '') IS NOT NULL
        OR NULLIF(btrim(p.rejection_reason), '') IS NOT NULL
        OR lower(btrim(p.source_status)) IN ({rejected})
    UNION ALL
    -- 2) Rechazos que solo existen a nivel de cobro (sin pago enlazado).
    SELECT 'charge', c.id::text, c.source, c.id, c.subscription_id,
           NULLIF(btrim(c.latest_rejection_code), ''), NULLIF(btrim(c.latest_rejection_reason), ''),
           c.latest_rejection_at, c.amount, c.currency, c.due_at
      FROM public.core_charges c
     WHERE c.latest_rejection_payment_id IS NULL
       AND c.latest_rejection_at IS NOT NULL
    UNION ALL
    -- 3) Glosas capturadas que aún no tienen pago ni cobro rechazado en el núcleo (evita contar dos veces).
    SELECT 'detail', d.id::text, d.source, c.id, coalesce(c.subscription_id, s.id),
           NULLIF(btrim(d.code), ''), NULLIF(btrim(d.reason), ''),
           coalesce(d.rejected_at, d.captured_at), coalesce(d.amount, c.amount), c.currency, c.due_at
      FROM public.payment_rejection_details d
      LEFT JOIN public.core_charges c ON c.source = d.source AND c.external_id = d.charge_external_id
      LEFT JOIN public.core_subscriptions s ON s.source = d.source AND s.external_id = d.subscription_external_id
     WHERE (NULLIF(btrim(d.code), '') IS NOT NULL OR NULLIF(btrim(d.reason), '') IS NOT NULL)
       AND NOT EXISTS (
             SELECT 1 FROM public.core_payments p
              WHERE p.source = d.source AND p.external_id = d.payment_external_id
                AND (NULLIF(btrim(p.rejection_code), '') IS NOT NULL
                     OR NULLIF(btrim(p.rejection_reason), '') IS NOT NULL
                     OR lower(btrim(p.source_status)) IN ({rejected})))
       AND NOT (c.id IS NOT NULL AND c.latest_rejection_at IS NOT NULL AND c.latest_rejection_payment_id IS NULL)
),
enriched AS (
    SELECT e.*, s.client_id,
           CASE WHEN e.charge_id IS NOT NULL THEN 'charge:' || e.charge_id::text
                WHEN e.subscription_id IS NOT NULL THEN 'subscription:' || e.subscription_id::text
                ELSE 'event:' || e.evidence_origin || ':' || e.event_key END AS episode_key
      FROM events e
      LEFT JOIN public.core_subscriptions s ON s.id = e.subscription_id
)
SELECT
    {pseudo("e.evidence_origin || ':' || e.event_key", "event")} AS event_pseudo_id,
    {pseudo("e.episode_key", "episode")} AS episode_pseudo_id,
    {pseudo("e.subscription_id", "subscription")} AS subscription_pseudo_id,
    {pseudo("e.client_id", "client")} AS client_pseudo_id,
    CASE WHEN lower(e.source) LIKE 'virtualpos%' OR lower(e.source) LIKE 'vp%' THEN 'virtualpos'
         ELSE lower(e.source) END AS channel,
    lower(e.source) AS source,
    e.evidence_origin,
    e.code AS rejection_code,
    {pseudo("e.reason", "reason")} AS reason_hmac,
    (e.reason IS NOT NULL) AS has_reason,
    (e.rejected_at AT TIME ZONE 'America/Santiago')::date AS rejected_on,
    (e.due_at AT TIME ZONE 'America/Santiago')::date AS due_on,
    ((e.rejected_at AT TIME ZONE 'America/Santiago')::date
        - (e.due_at AT TIME ZONE 'America/Santiago')::date) AS days_from_due,
    CASE WHEN e.amount IS NULL THEN NULL
         WHEN e.amount < 5000 THEN '0-4999'
         WHEN e.amount < 10000 THEN '5000-9999'
         WHEN e.amount < 20000 THEN '10000-19999'
         WHEN e.amount < 50000 THEN '20000-49999'
         ELSE '50000+' END AS amount_band,
    upper(e.currency) AS currency,
    row_number() OVER (PARTITION BY e.episode_key ORDER BY e.rejected_at NULLS LAST, e.event_key) AS attempt_number,
    (e.rejected_at IS NOT NULL AND e.rejected_at + interval '30 days' <= now()) AS outcome_observable,
    CASE WHEN e.rejected_at IS NULL OR e.rejected_at + interval '30 days' > now() THEN NULL
         ELSE EXISTS (
             SELECT 1 FROM public.core_payments q
              WHERE lower(btrim(q.source_status)) IN ({paid})
                AND q.occurred_at > e.rejected_at
                AND q.occurred_at <= e.rejected_at + interval '30 days'
                AND (q.amount IS NULL OR e.amount IS NULL OR q.amount >= e.amount)
                AND ((e.charge_id IS NOT NULL AND q.charge_id = e.charge_id)
                     OR (e.charge_id IS NULL AND e.subscription_id IS NOT NULL
                         AND q.subscription_id = e.subscription_id))
         ) END AS recovered_30d,
    'ml-export-v1'::text AS export_version
  FROM enriched e
  CROSS JOIN k
"""


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS ml_export_private")
    op.execute("CREATE SCHEMA IF NOT EXISTS ml_export")
    # pgcrypto es una extensión de confianza (PG13+): la puede crear el dueño de la base.
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA ml_export_private")
    bind = op.get_bind()
    crypto_schema = bind.exec_driver_sql(
        "SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace WHERE e.extname = 'pgcrypto'"
    ).scalar_one()
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS ml_export_private.hmac_key (
            id smallint PRIMARY KEY DEFAULT 1 CHECK (id = 1),
            key bytea NOT NULL CHECK (octet_length(key) >= 32),
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(_view_sql(crypto_schema))
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{READER_ROLE}') THEN
                CREATE ROLE {READER_ROLE} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION;
            END IF;
        END
        $$
        """
    )
    op.execute(f"REVOKE ALL ON SCHEMA ml_export_private FROM PUBLIC, {READER_ROLE}")
    op.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA ml_export_private FROM PUBLIC, {READER_ROLE}")
    op.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {READER_ROLE}")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {READER_ROLE}")
    op.execute("REVOKE ALL ON SCHEMA ml_export FROM PUBLIC")
    op.execute(f"GRANT USAGE ON SCHEMA ml_export TO {READER_ROLE}")
    op.execute(f"GRANT SELECT ON ml_export.rejection_events TO {READER_ROLE}")
    # Las funciones de pgcrypto conservan EXECUTE para PUBLIC: Postgres exige ese permiso a quien consulta la vista.
    # Llamarlas por fuera no sirve de nada sin la clave, que vive en una tabla que el rol no puede leer.


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS ml_export.rejection_events")
    op.execute("DROP SCHEMA IF EXISTS ml_export CASCADE")
    op.execute("DROP SCHEMA IF EXISTS ml_export_private CASCADE")
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{READER_ROLE}') THEN
                EXECUTE 'DROP OWNED BY {READER_ROLE}';
                BEGIN
                    EXECUTE 'DROP ROLE {READER_ROLE}';
                EXCEPTION WHEN dependent_objects_still_exist THEN
                    RAISE NOTICE 'El rol {READER_ROLE} tiene permisos en otra base; se conserva.';
                END;
            END IF;
        END
        $$
        """
    )
