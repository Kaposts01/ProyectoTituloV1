"""Precalentado del resumen de la jefatura (PERF-DASH-02).

Cada pocos minutos deja calculado el resumen del mes en curso con los cuatro canales, si sus datos cambiaron, para que
la primera visita al Dashboard después de una sincronización no espere el cálculo (~1,5-2 s). Solo lee. No escribe en
`sync_runs` ni en `etl_runs`. Un tick fallido no tumba el scheduler.
"""

from __future__ import annotations

import asyncio
import logging

from app.db.session import SessionLocal
from app.services.dashboard_general_cache import warm_general_summary

logger = logging.getLogger(__name__)

JOB_DASHBOARD_WARM = "dashboard_general_warm"
WARM_MINUTES = 3


def _warm_sync() -> None:
    db = SessionLocal()
    try:
        if warm_general_summary(db):
            logger.info("dashboard_general_warm: resumen recalculado")
    finally:
        db.close()


async def warm_dashboard_general() -> None:
    try:
        await asyncio.to_thread(_warm_sync)
    except Exception as exc:  # noqa: BLE001 - un tick fallido no debe tumbar el scheduler
        logger.warning("dashboard_general_warm: tick fallido (%s)", type(exc).__name__)
