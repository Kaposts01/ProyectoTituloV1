"""Sincronización Payku: clientes, planes, suscripciones + transacciones embebidas.

Las transacciones de suscripción vienen embebidas en el payload de cada suscripción
(campo 'transactions'). No se usa el endpoint /api/transaction porque requiere filtro
de fecha y hace timeout en datos históricos.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.integrations.payku.client import (
    PaykuClient,
    is_failed_response,
    is_no_records_response,
)
from app.models.sync_run import SyncRun
from app.services.channel_removals import detect_removals
from app.services.channel_store import store_payku_resources
from app.services.payload_sanitization import sanitize_payload
from app.services.read_only_provider_sync import safe_error_message, store_records
from app.services.sync_metrics import resource_timer
from app.services.sync_progress import ProgressCallback

log = logging.getLogger(__name__)

SOURCE = "payku"
_PER_PAGE = 100
_MAX_PAGES = 2_000


def _records_from(response: Any) -> list[dict[str, Any]]:
    if isinstance(response, list):
        return [r for r in response if isinstance(r, dict)]
    if isinstance(response, dict):
        for key in ("customers", "subscriptions", "plans", "data", "results", "items"):
            val = response.get(key)
            if isinstance(val, list):
                return [r for r in val if isinstance(r, dict)]
        # Al pedir una pagina posterior a la ultima, Payku responde
        # {"status": "failed", "type": "there are no records"}. Es una coleccion
        # vacia, no un error: ocurre siempre que el total es multiplo de per_page.
        if _is_empty_page(response):
            return []
        # Si la ultima pagina trae un solo registro, Payku lo devuelve suelto, sin la lista envolvente:
        # `{"status": ..., "id": ..., "client": {...}, ...}` (medido el 2026-12-13 con 5.701 suscripciones,
        # pagina 58 de 100 por pagina). Es una coleccion de uno, no un error.
        if _is_single_record(response):
            return [response]
    raise ValueError("Payku returned an unexpected collection response envelope")


def _is_single_record(response: dict[str, Any]) -> bool:
    # Un error de negocio (`status: "failed"`) nunca cuenta como registro, aunque traiga `id`: sigue lanzando.
    record_id = response.get("id")
    has_id = isinstance(record_id, (str, int)) and not isinstance(record_id, bool) and str(record_id).strip() != ""
    return has_id and not is_failed_response(response)


def _is_empty_page(response: dict[str, Any]) -> bool:
    # La forma exacta vive en el cliente (d188): los listados la reciben tal cual; el resto de "failed" ya lanza.
    return is_no_records_response(response)


def _has_more(records: list, per_page: int) -> bool:
    return len(records) == per_page


async def sync_payku(
    db: Session,
    progress_callback: ProgressCallback | None = None,
) -> SyncRun:
    run = SyncRun(source=SOURCE, status="running")
    db.add(run)
    db.commit()
    db.refresh(run)

    try:
        async with PaykuClient() as client:
            processed = 0

            # ── Clientes ────────────────────────────────────────────────
            page, total = 1, 0
            client_timer = resource_timer(SOURCE, "client")
            while True:
                if page > _MAX_PAGES:
                    raise RuntimeError("Payku client pagination exceeded the safety limit")
                with client_timer.api():
                    resp = await client.list_clients(page=page, per_page=_PER_PAGE)
                recs = _records_from(resp)
                sanitized = [sanitize_payload(r) for r in recs]
                total += len(sanitized)
                with client_timer.upsert(len(sanitized)):
                    processed += store_records(db, SOURCE, "client", sanitized)
                    store_payku_resources(db, "client", sanitized)
                if progress_callback:
                    progress_callback("client", page, total, None, None)
                if not _has_more(recs, _PER_PAGE):
                    break
                page += 1
            client_timer.finish()

            # ── Planes (no paginados) ────────────────────────────────────
            plan_timer = resource_timer(SOURCE, "plan")
            with plan_timer.api():
                resp = await client.list_plans()
            recs = _records_from(resp)
            sanitized = [sanitize_payload(r) for r in recs]
            with plan_timer.upsert(len(sanitized)):
                processed += store_records(db, SOURCE, "plan", sanitized)
                store_payku_resources(db, "plan", sanitized)
            plan_timer.finish()
            if progress_callback:
                progress_callback("plan", 1, len(sanitized), len(sanitized), 1)

            # ── Suscripciones + transacciones embebidas ──────────────────
            page, sub_total, tx_total = 1, 0, 0
            subs_started = datetime.now(UTC)
            sub_timer = resource_timer(SOURCE, "subscription")
            tx_timer = resource_timer(SOURCE, "transaction")  # embebidas en cada suscripcion
            while True:
                if page > _MAX_PAGES:
                    raise RuntimeError("Payku subscription pagination exceeded the safety limit")
                with sub_timer.api():
                    resp = await client.list_subscriptions(page=page, per_page=_PER_PAGE)
                subs = _records_from(resp)
                sanitized_subs = [sanitize_payload(s) for s in subs]
                sub_total += len(sanitized_subs)
                with sub_timer.upsert(len(sanitized_subs)):
                    processed += store_records(db, SOURCE, "subscription", sanitized_subs)
                    store_payku_resources(db, "subscription", sanitized_subs)

                # Extraer transacciones embebidas en cada suscripción
                for sub in sanitized_subs:
                    sub_id = sub.get("id") or sub.get("__external_id")
                    embedded = sub.get("transactions") or []
                    if not isinstance(embedded, list) or not embedded:
                        continue
                    tx_batch = [
                        {**t, "__subscription_id": sub_id}
                        for t in embedded
                        if isinstance(t, dict)
                    ]
                    sanitized_txs = [sanitize_payload(t) for t in tx_batch]
                    with tx_timer.upsert(len(sanitized_txs)):
                        processed += store_records(db, SOURCE, "transaction", sanitized_txs)
                        store_payku_resources(db, "transaction", sanitized_txs)
                    tx_total += len(sanitized_txs)

                if progress_callback:
                    progress_callback("subscription", page, sub_total, None, None)
                    if tx_total:
                        progress_callback("transaction", page, tx_total, None, None)
                if not _has_more(subs, _PER_PAGE):
                    break
                page += 1
            sub_timer.finish()
            tx_timer.finish()

        # SYNC-D-13: sin ventana y sin corte (el tope de paginas lanza): llegar aqui = lectura completa.
        detect_removals(db, SOURCE, seen_since=subs_started, complete=True, run_id=run.id)
        run.status = "completed"
        run.records_processed = processed
        run.finished_at = datetime.now(UTC)
        db.commit()
    except Exception as exc:
        db.rollback()
        run.status = "failed"
        run.error_message = safe_error_message(
            exc, (settings.payku_api_key, settings.payku_secret_key)
        )
        run.finished_at = datetime.now(UTC)
        db.add(run)
        db.commit()
        raise

    _verify_manual_amount_tasks(db)
    return run


def _verify_manual_amount_tasks(db: Session) -> None:
    """MGT-14 (d108): cierra las tareas manuales de cambio de monto cuyo monto nuevo ya trajo esta sincronizacion.
    Fuera del bloque de la sync: un fallo aqui NUNCA marca la sincronizacion como fallida (solo se registra)."""
    from app.services.manual_tasks import verify_payku_amount_tasks

    try:
        closed = verify_payku_amount_tasks(db)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        log.warning("payku: no se pudo verificar las tareas de monto (%s)", type(exc).__name__)
        return
    if closed:
        log.info("payku: %d tarea(s) de cambio de monto verificadas por la sincronizacion", len(closed))
