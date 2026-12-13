"""Caché del resumen de la jefatura (`GET /api/v1/dashboard/general`, PERF-DASH-02).

El resumen recorre la historia completa de suscripciones y cobros de los cuatro canales (~1,5-2 s en producción). Sus
datos solo cambian cuando una sincronización, la consolidación, una importación de TCH o una operación escriben en las
tablas que lee, así que se guarda en memoria y se reutiliza mientras esas tablas no cambien.

Versión de los datos: la suma de inserciones, actualizaciones y borrados que PostgreSQL lleva por tabla
(`pg_stat_user_tables`) en las tablas del resumen. Detecta escrituras de cualquier proceso (los scripts de sync corren
fuera del API), cuesta milisegundos y no lee filas. Las estadísticas se publican al terminar cada transacción, con un
retraso de segundos en el peor caso; además, la entrada vence a los `MAX_AGE_SECONDS` como red de seguridad.

La clave incluye el mes pedido, los canales permitidos (el filtro de permisos ya viene resuelto) y el día de Chile:
las clasificaciones del resumen (vencido, por cobrar, mes en curso) dependen de la fecha.

`warm_general_summary` lo deja calculado para el caso más común (mes en curso, los cuatro canales) desde el scheduler,
para que la primera visita después de una sincronización no espere el cálculo.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from app.services import rejected_month
from app.services.dashboard_general import CHANNELS, build_general_summary

logger = logging.getLogger(__name__)

# Tablas que lee `build_general_summary` (directa o indirectamente). Una prueba compara esta lista con las tablas de las
# consultas que el resumen ejecuta: si se agrega una lectura nueva sin sumarla aquí, la prueba falla.
SUMMARY_TABLES: tuple[str, ...] = (
    "subscriptions",
    "charges",
    "payments",
    "payment_methods",
    "plans",
    "p_transactions",
    "tch_recaudacion_mensual",
    "tch_suscripciones",
    "tch_transacciones",
    "vp_charges",
)
MAX_AGE_SECONDS = 15 * 60
# Las pruebas lo apagan (conftest): trabajan en transacciones que se revierten, y los contadores de PostgreSQL no
# cambian con datos sin confirmar.
ENABLED = True
_MAX_ENTRIES = 64

_lock = threading.Lock()
_entries: dict[tuple[str, tuple[str, ...], str], tuple[int, float, dict[str, Any]]] = {}

_VERSION_SQL = text(
    "SELECT coalesce(sum(n_tup_ins + n_tup_upd + n_tup_del), 0)::bigint "
    "FROM pg_stat_user_tables WHERE schemaname = current_schema() AND relname IN :tables"
).bindparams(bindparam("tables", expanding=True))


def data_version(db: Session) -> int:
    """Contador de escrituras de las tablas del resumen; cambia con cualquier INSERT/UPDATE/DELETE en ellas."""
    return int(db.execute(_VERSION_SQL, {"tables": list(SUMMARY_TABLES)}).scalar_one())


def clear() -> None:
    with _lock:
        _entries.clear()


def cached_general_summary(db: Session, month: str | None, channels: list[str]) -> dict[str, Any]:
    """`build_general_summary` con caché por versión de datos. El resultado no se debe modificar."""
    if not ENABLED:
        return build_general_summary(db, month, channels)
    today = rejected_month.now_chile().date()
    key = (month or "", tuple(channels), today.isoformat())
    version = data_version(db)
    now = time.monotonic()
    with _lock:
        hit = _entries.get(key)
    if hit is not None and hit[0] == version and now - hit[1] < MAX_AGE_SECONDS:
        return hit[2]
    summary = build_general_summary(db, month, channels)
    with _lock:
        if len(_entries) >= _MAX_ENTRIES:
            _entries.clear()
        _entries[key] = (version, now, summary)
    return summary


def warm_general_summary(db: Session) -> bool:
    """Calcula (si hace falta) el resumen del mes en curso con los cuatro canales. Devuelve True si recalculó."""
    today = rejected_month.now_chile().date()
    key = ("", tuple(CHANNELS), today.isoformat())
    with _lock:
        before = _entries.get(key)
    after = cached_general_summary(db, None, list(CHANNELS))
    return before is None or before[2] is not after
