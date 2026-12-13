"""Motor APScheduler: singleton AsyncIOScheduler con persistencia en PostgreSQL."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from apscheduler.events import EVENT_JOB_EXECUTED
from apscheduler.executors.asyncio import AsyncIOExecutor
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.core.config import settings

logger = logging.getLogger(__name__)

_scheduler: AsyncIOScheduler | None = None

# d139c: ultimo job del scheduler terminado sin excepcion (en memoria; lo lee GET /api/v1/health/heartbeat).
_last_job_success_at: datetime | None = None
_listener_installed: set[int] = set()

JOB_SYNC_ALL = "sync_all_channels"
JOB_SYNC_RETRY = "retry_failed_channels"
JOB_WEBHOOK_PROCESSOR = "webhook_processor"
JOB_TARGETED_RECONCILE = "reconcile_targeted"


def get_scheduler() -> AsyncIOScheduler:
    global _scheduler
    if _scheduler is None:
        _scheduler = AsyncIOScheduler(
            jobstores={"default": SQLAlchemyJobStore(url=settings.database_url)},
            executors={"default": AsyncIOExecutor()},
            job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 3600},
            timezone="America/Santiago",
        )
    return _scheduler


def _on_job_executed(event) -> None:
    global _last_job_success_at
    if getattr(event, "exception", None) is None:
        _last_job_success_at = datetime.now(UTC)


def last_job_success_at() -> datetime | None:
    return _last_job_success_at


def scheduler_running() -> bool:
    """True si el scheduler de este proceso esta corriendo (sin crearlo si no existe)."""
    return bool(_scheduler is not None and _scheduler.running)


def install_heartbeat_listener(scheduler: AsyncIOScheduler) -> None:
    if id(scheduler) in _listener_installed:
        return
    scheduler.add_listener(_on_job_executed, EVENT_JOB_EXECUTED)
    _listener_installed.add(id(scheduler))


def register_jobs(scheduler: AsyncIOScheduler) -> None:
    from app.scheduler.jobs.retry_failed import retry_failed_channels
    from app.scheduler.jobs.sync_all import sync_all_channels

    if not scheduler.get_job(JOB_SYNC_ALL):
        scheduler.add_job(
            sync_all_channels,
            trigger="cron",
            hour=2,
            minute=0,
            id=JOB_SYNC_ALL,
            name="Sincronización diaria de canales",
            replace_existing=True,
        )
        logger.info("Job '%s' registrado (02:00 America/Santiago).", JOB_SYNC_ALL)
    else:
        logger.info("Job '%s' ya registrado en DB, omitiendo.", JOB_SYNC_ALL)

    if not scheduler.get_job(JOB_SYNC_RETRY):
        scheduler.add_job(
            retry_failed_channels,
            trigger="cron",
            hour=4,
            minute=0,
            id=JOB_SYNC_RETRY,
            name="Reintento canales fallidos",
            replace_existing=True,
        )
        logger.info("Job '%s' registrado (04:00 America/Santiago).", JOB_SYNC_RETRY)
    else:
        logger.info("Job '%s' ya registrado en DB, omitiendo.", JOB_SYNC_RETRY)

    # Facturacion gestionada (solo lectura hacia el proveedor). 03:00: despues del sync de las 02:00 (datos frescos
    # para JB-36) y antes del reintento de las 04:00.
    from app.scheduler.jobs.billing_jobs import (
        JOB_BILLING_EXPIRE,
        JOB_BILLING_RENEWAL,
        JOB_BILLING_SWEEP,
        billing_expire_requests,
        billing_renewal_check,
        billing_sweep_applying,
    )

    if not scheduler.get_job(JOB_BILLING_RENEWAL):
        scheduler.add_job(
            billing_renewal_check,
            trigger="cron",
            hour=3,
            minute=0,
            id=JOB_BILLING_RENEWAL,
            name="Chequeo de renovación de calendario",
            replace_existing=True,
        )
        logger.info("Job '%s' registrado (03:00 America/Santiago).", JOB_BILLING_RENEWAL)
    if not scheduler.get_job(JOB_BILLING_EXPIRE):
        scheduler.add_job(
            billing_expire_requests,
            trigger="cron",
            minute=10,
            id=JOB_BILLING_EXPIRE,
            name="Expiración de solicitudes de cambio",
            replace_existing=True,
        )
        logger.info("Job '%s' registrado (cada hora, minuto 10).", JOB_BILLING_EXPIRE)
    if not scheduler.get_job(JOB_BILLING_SWEEP):
        # :05/:20/:35/:50 para no chocar con la expiracion de :10 (ambos tocan billing_change_requests).
        scheduler.add_job(
            billing_sweep_applying,
            trigger="cron",
            minute="5,20,35,50",
            id=JOB_BILLING_SWEEP,
            name="Barrido de solicitudes atascadas en 'aplicando'",
            replace_existing=True,
        )
        logger.info("Job '%s' registrado (cada 15 min: :05/:20/:35/:50).", JOB_BILLING_SWEEP)

    # BILL-10: controles de consistencia de la Opcion A (03:30, despues del chequeo de renovacion). Detras de
    # BILLING_CONSISTENCY_CHECK_ENABLED (apagada por defecto): con la bandera apagada el job no hace nada.
    from app.scheduler.jobs.billing_jobs import (
        JOB_BILLING_CONSISTENCY,
        billing_consistency_check,
    )

    if not scheduler.get_job(JOB_BILLING_CONSISTENCY):
        scheduler.add_job(
            billing_consistency_check,
            trigger="cron",
            hour=3,
            minute=30,
            id=JOB_BILLING_CONSISTENCY,
            name="Controles de consistencia de cambios de cobro",
            replace_existing=True,
        )
        logger.info("Job '%s' registrado (03:30; detras de BILLING_CONSISTENCY_CHECK_ENABLED).", JOB_BILLING_CONSISTENCY)

    # Bajas de suscripcion (MGT-07..10): expiracion de solicitudes `pending` (cada hora, :25) y barredor de `applying`
    # atascadas (cada 15 min, :08/:23/:38/:53; no chocan con los de la Opcion A en :05/:10/:20/:35/:50). Filas en
    # `sync_runs` con el prefijo `cancellation_`, excluido de los KPI de canales.
    from app.scheduler.jobs.cancellation_jobs import (
        JOB_CANCELLATION_EXPIRE,
        JOB_CANCELLATION_SWEEP,
        cancellation_expire_requests,
        cancellation_sweep_applying,
    )

    if not scheduler.get_job(JOB_CANCELLATION_EXPIRE):
        scheduler.add_job(
            cancellation_expire_requests,
            trigger="cron",
            minute=25,
            id=JOB_CANCELLATION_EXPIRE,
            name="Expiración de solicitudes de baja",
            replace_existing=True,
        )
        logger.info("Job '%s' registrado (cada hora, minuto 25).", JOB_CANCELLATION_EXPIRE)
    if not scheduler.get_job(JOB_CANCELLATION_SWEEP):
        scheduler.add_job(
            cancellation_sweep_applying,
            trigger="cron",
            minute="8,23,38,53",
            id=JOB_CANCELLATION_SWEEP,
            name="Barrido de bajas atascadas en 'applying'",
            replace_existing=True,
        )
        logger.info("Job '%s' registrado (cada 15 min: :08/:23/:38/:53).", JOB_CANCELLATION_SWEEP)

    # RT-05: procesador de la cola de webhooks (cada minuto). Detras de WEBHOOK_PROCESSOR_ENABLED (apagada por defecto);
    # la exclusion entre workers la da FOR UPDATE SKIP LOCKED dentro del procesador.
    from app.scheduler.jobs.webhook_jobs import process_webhook_queue

    if not scheduler.get_job(JOB_WEBHOOK_PROCESSOR):
        scheduler.add_job(
            process_webhook_queue,
            trigger="interval",
            minutes=1,
            id=JOB_WEBHOOK_PROCESSOR,
            name="Procesador de webhooks",
            replace_existing=True,
        )
        logger.info("Job '%s' registrado (cada minuto; detras de WEBHOOK_PROCESSOR_ENABLED).", JOB_WEBHOOK_PROCESSOR)

    # RT-06: reconciliacion dirigida (cada 3 h de 07:00 a 22:00, D10). Detras de TARGETED_RECONCILE_ENABLED (apagada).
    from app.scheduler.jobs.reconcile_targeted import reconcile_targeted

    if not scheduler.get_job(JOB_TARGETED_RECONCILE):
        scheduler.add_job(
            reconcile_targeted,
            trigger="cron",
            hour="7,10,13,16,19,22",
            minute=0,
            id=JOB_TARGETED_RECONCILE,
            name="Reconciliación dirigida por ventana de riesgo",
            replace_existing=True,
        )
        logger.info("Job '%s' registrado (07,10,13,16,19,22 h; detras de TARGETED_RECONCILE_ENABLED).", JOB_TARGETED_RECONCILE)

    # SYNC-D-08: alertas por correo (cada 15 min; :02/:17/:32/:47 para no chocar con los barridos de :05/:20/:35/:50).
    # Detras de ALERTS_ENABLED (apagada por defecto): con la bandera apagada el job no hace nada.
    from app.scheduler.jobs.alert_jobs import JOB_ALERTS, check_alerts

    if not scheduler.get_job(JOB_ALERTS):
        scheduler.add_job(
            check_alerts,
            trigger="cron",
            minute="2,17,32,47",
            id=JOB_ALERTS,
            name="Alertas de sincronización por correo",
            replace_existing=True,
        )
        logger.info("Job '%s' registrado (cada 15 min; detras de ALERTS_ENABLED).", JOB_ALERTS)

    # VP-PAR-11: paridad diaria reportes PAT vs base (solo lectura, al log). 06:40, despues de la sync de las 02:00 y del
    # reintento. Detras de VP_PARITY_CHECK_ENABLED (apagada por defecto): con la bandera apagada el job no hace nada.
    from app.scheduler.jobs.vp_parity_job import JOB_VP_PARITY, vp_parity_check

    if not scheduler.get_job(JOB_VP_PARITY):
        scheduler.add_job(
            vp_parity_check,
            trigger="cron",
            hour=6,
            minute=40,
            id=JOB_VP_PARITY,
            name="Paridad VirtualPOS reportes PAT vs base",
            replace_existing=True,
        )
        logger.info("Job '%s' registrado (06:40; detras de VP_PARITY_CHECK_ENABLED).", JOB_VP_PARITY)

    # SYNC-O-09: niveles caliente y frio (D10). La tibia es `sync_all_channels` de las 02:00. Detras de SYNC_TIERS_ENABLED
    # (apagada por defecto): con la bandera apagada los dos jobs no hacen nada. La caliente exige ademas las ventanas.
    from app.scheduler.jobs.sync_tiers import (
        HOT_HOURS,
        JOB_SYNC_COLD,
        JOB_SYNC_HOT,
        sync_cold,
        sync_hot,
    )

    if not scheduler.get_job(JOB_SYNC_HOT):
        scheduler.add_job(
            sync_hot,
            trigger="cron",
            hour=HOT_HOURS,
            minute=30,
            id=JOB_SYNC_HOT,
            name="Sincronización caliente (por ventana)",
            replace_existing=True,
        )
        logger.info("Job '%s' registrado (%s h, minuto 30; detras de SYNC_TIERS_ENABLED).", JOB_SYNC_HOT, HOT_HOURS)
    if not scheduler.get_job(JOB_SYNC_COLD):
        scheduler.add_job(
            sync_cold,
            trigger="cron",
            day_of_week="sun",
            hour=1,
            minute=0,
            id=JOB_SYNC_COLD,
            name="Sincronización fría (lectura completa)",
            replace_existing=True,
        )
        logger.info("Job '%s' registrado (domingo 01:00; detras de SYNC_TIERS_ENABLED).", JOB_SYNC_COLD)

    _register_report_jobs(scheduler)
    _register_dashboard_jobs(scheduler)


def _register_dashboard_jobs(scheduler: AsyncIOScheduler) -> None:
    from app.scheduler.jobs.dashboard_jobs import (
        JOB_DASHBOARD_WARM,
        WARM_MINUTES,
        warm_dashboard_general,
    )

    if not scheduler.get_job(JOB_DASHBOARD_WARM):
        scheduler.add_job(
            warm_dashboard_general,
            trigger="interval",
            minutes=WARM_MINUTES,
            next_run_time=datetime.now(UTC) + timedelta(seconds=30),
            id=JOB_DASHBOARD_WARM,
            name="Precalentado del Dashboard general",
            replace_existing=True,
            coalesce=True,
            max_instances=1,
        )
        logger.info("Job '%s' registrado (cada %d minutos).", JOB_DASHBOARD_WARM, WARM_MINUTES)


def _register_report_jobs(scheduler: AsyncIOScheduler) -> None:
    """REP-02: reportes por correo. Semanal: lunes 07:30. Mensual: chequeo diario 07:45 que envia el ultimo cierre
    vencido si falta (el primer dia habil es el caso normal). Detras de REPORTS_WEEKLY_ENABLED / REPORTS_MONTHLY_ENABLED (apagadas). `misfire_grace_time` de 6 h con
    `coalesce`: si el backend estuvo caido, el job se ejecuta tarde (la tabla `report_dispatches` evita el doble envio).
    Se registra solo si falta (para no perder una ejecucion vencida al reiniciar); si cambio la hora por variable de
    entorno, se reprograma."""
    from apscheduler.triggers.cron import CronTrigger

    from app.scheduler.jobs.report_jobs import (
        CATCH_UP_DELAY_SECONDS,
        JOB_REPORT_CATCHUP,
        JOB_REPORT_MONTHLY,
        JOB_REPORT_WEEKLY,
        MISFIRE_GRACE_SECONDS,
        MONTHLY_MINUTE,
        WEEKLY_MINUTE,
        report_catch_up,
        report_monthly,
        report_weekly,
    )

    specs = (
        (JOB_REPORT_WEEKLY, report_weekly, "Resumen semanal por correo",
         CronTrigger(day_of_week="mon", hour=settings.report_weekly_hour, minute=WEEKLY_MINUTE,
                     timezone="America/Santiago")),
        (JOB_REPORT_MONTHLY, report_monthly, "Cierre mensual por correo (primer día hábil)",
         CronTrigger(hour=settings.report_monthly_hour, minute=MONTHLY_MINUTE, timezone="America/Santiago")),
    )
    for job_id, func, name, trigger in specs:
        existing = scheduler.get_job(job_id)
        if existing is None:
            scheduler.add_job(
                func,
                trigger=trigger,
                id=job_id,
                name=name,
                coalesce=True,
                max_instances=1,
                misfire_grace_time=MISFIRE_GRACE_SECONDS,
                replace_existing=True,
            )
            logger.info("Job '%s' registrado (%s; detras de su bandera REPORTS_*).", job_id, trigger)
        elif str(existing.trigger) != str(trigger):
            scheduler.reschedule_job(job_id, trigger=trigger)
            logger.info("Job '%s' reprogramado (%s).", job_id, trigger)

    # Envio tardio tras un reinicio: una sola vez, poco despues de arrancar.
    if scheduler.get_job(JOB_REPORT_CATCHUP) is None:
        scheduler.add_job(
            report_catch_up,
            trigger="date",
            run_date=datetime.now(UTC) + timedelta(seconds=CATCH_UP_DELAY_SECONDS),
            id=JOB_REPORT_CATCHUP,
            name="Envío tardío de reportes vencidos",
            misfire_grace_time=MISFIRE_GRACE_SECONDS,
            replace_existing=True,
        )
