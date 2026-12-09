"""ML-PRIV-03: la vista de exportación entrega la glosa normalizada, solo si es común (k-anonimato).

El modelo de texto P1 (char_tfidf) necesita la glosa como texto, y la versión 1 de la vista solo daba su HMAC.
Esta versión agrega dos columnas al final de `ml_export.rejection_events` (contrato `ml-export-v2`):

- `reason_template`: la glosa en minúsculas, sin tildes, con los correos cambiados por `<email>`, las cifras
  (montos, fechas, RUT, números de tarjeta o de operación) por `#`, los espacios colapsados y cortada a 160
  caracteres. Se entrega SOLO si esa misma plantilla aparece en al menos `K_MIN_CLIENTS` clientes distintos;
  si no, va NULL. Así una glosa con un nombre, una dirección u otro dato propio de una persona nunca sale.
- `reason_suppressed`: verdadero cuando había glosa pero se ocultó por ser poco común.

Las columnas de la versión 1 no cambian. El rol `ml_export_reader` conserva solo SELECT sobre la vista.

Aplicarla en la base real requiere confirmación del usuario en el chat.

Revision ID: 20261209_0087
Revises: 20261209_0086
Create Date: 2026-12-09 15:00:00
"""

import importlib.util
from pathlib import Path

from alembic import op

revision = "20261209_0087"
down_revision = "20261209_0086"
branch_labels = None
depends_on = None

READER_ROLE = "ml_export_reader"
K_MIN_CLIENTS = 10
TEMPLATE_MAX_CHARS = 160


def _v1():
    path = Path(__file__).with_name("20261209_0086_ml_export_view.py")
    spec = importlib.util.spec_from_file_location("_ml_export_v1", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _replace_once(sql: str, old: str, new: str) -> str:
    if sql.count(old) != 1:
        raise RuntimeError("La vista v1 no tiene el fragmento esperado; revisa la migración 0087.")
    return sql.replace(old, new)


def _template_expr(column: str) -> str:
    lowered = f"translate(lower({column}), 'áéíóúàèìòùäëïöüñç', 'aeiouaeiouaeiounc')"
    no_email = f"regexp_replace({lowered}, '[[:alnum:]._%+-]+@[[:alnum:].-]+', '<email>', 'g')"
    # Cifras con separadores (12.345.678-k, 1.990, 09/12/2026, 4111 1111…) quedan en un solo «#».
    no_digits = f"regexp_replace({no_email}, '[0-9]+([.,:/ -]*[0-9]+)*(-k)?', '#', 'g')"
    collapsed = f"btrim(regexp_replace({no_digits}, '\\s+', ' ', 'g'))"
    return f"NULLIF(left({collapsed}, {TEMPLATE_MAX_CHARS}), '')"


def _view_v2_sql(crypto_schema: str) -> str:
    sql = _v1()._view_sql(crypto_schema)
    sql = _replace_once(
        sql,
        "      FROM events e\n      LEFT JOIN public.core_subscriptions s ON s.id = e.subscription_id\n)",
        f"""      FROM events e
      LEFT JOIN public.core_subscriptions s ON s.id = e.subscription_id
),
templated AS (
    SELECT en.*, {_template_expr("en.reason")} AS reason_template_raw
      FROM enriched en
),
template_support AS (
    -- Clientes distintos por plantilla; un evento sin cliente cuenta como uno propio.
    SELECT reason_template_raw,
           count(DISTINCT coalesce('client:' || client_id::text, 'event:' || evidence_origin || ':' || event_key)) AS n
      FROM templated
     WHERE reason_template_raw IS NOT NULL
     GROUP BY reason_template_raw
)""",
    )
    sql = _replace_once(
        sql,
        "    'ml-export-v1'::text AS export_version\n  FROM enriched e\n  CROSS JOIN k\n",
        f"""    'ml-export-v2'::text AS export_version,
    CASE WHEN ts.n >= {K_MIN_CLIENTS} THEN e.reason_template_raw END AS reason_template,
    (e.reason_template_raw IS NOT NULL AND coalesce(ts.n, 0) < {K_MIN_CLIENTS}) AS reason_suppressed
  FROM templated e
  LEFT JOIN template_support ts ON ts.reason_template_raw = e.reason_template_raw
  CROSS JOIN k
""",
    )
    return sql


def _crypto_schema() -> str:
    return op.get_bind().exec_driver_sql(
        "SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace WHERE e.extname = 'pgcrypto'"
    ).scalar_one()


def _recreate(sql: str) -> None:
    op.execute("DROP VIEW IF EXISTS ml_export.rejection_events")
    op.execute(sql)
    op.execute("REVOKE ALL ON ml_export.rejection_events FROM PUBLIC")
    op.execute(f"GRANT SELECT ON ml_export.rejection_events TO {READER_ROLE}")


def upgrade() -> None:
    _recreate(_view_v2_sql(_crypto_schema()))


def downgrade() -> None:
    _recreate(_v1()._view_sql(_crypto_schema()))
