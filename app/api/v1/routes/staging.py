import re
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import (
    Date,
    Numeric,
    String,
    and_,
    case,
    cast,
    func,
    literal,
    or_,
    select,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session, aliased

from app.core.config import settings
from app.core.security import get_current_user, require_csrf, require_permissions
from app.db.session import SessionLocal
from app.models.auth import User
from app.models.crm import Charge as CCharge
from app.models.crm import Client as CClient
from app.models.crm import Payment as CPayment
from app.models.crm import PaymentMethod as CPaymentMethod
from app.models.crm import Plan as CPlan
from app.models.crm import Subscription as CSub
from app.models.payku_channel import PaykuTransaction as PkTx
from app.models.source_record import SourceRecord
from app.models.sync_run import SyncRun
from app.models.tch import (
    TchClient,
    TchMonthlyCollection,
    TchSubscription,
    TchTransaction,
)
from app.services import rejected_month
from app.services.account_masking import mask_account_fields
from app.services.channel_churn import CHURN_WINDOW_LABEL, closed_month_churn
from app.services.channel_consolidation import consolidate_to_centralized
from app.services.charge_rejection_display import DETAIL_FIELD as REJECTION_DETAIL_FIELD
from app.services.charge_rejection_display import charge_rejection_text
from app.services.charge_stats import (
    PENDING_DASHBOARD_STATES,
    charge_outcome,
    charge_rejection_stats,
    fmt_pct,
    is_future_charge,
    rejected_month_kpi,
    rejection_stats_by,
)
from app.services.payku_kpi_exclusion import not_excluded
from app.services.payku_sync import sync_payku
from app.services.rbac import permission_codes, source_permission
from app.services.rejected_month import REJECTED_TX_STATUSES, rejected_current_month
from app.services.status_history import CANCELLATION_STATES
from app.services.toku_active import EffectiveActive
from app.services.toku_sync import sync_toku
from app.services.virtualpos_sync import sync_virtualpos
from app.services.vp_current_amount import load_current_amount

router = APIRouter()
SOURCES = ("virtualpos", "toku", "payku")
PaginationOffset = Annotated[int, Query(ge=0)]
PaginationLimit = Annotated[int, Query(ge=1, le=100)]
ACTIVITY_FIELDS = {
    "virtualpos": ("payment", ("order", "authorized_at"), ("order", "amount"), ("order", "status")),
    "toku": ("invoice", ("due_date",), ("amount",), ("status",)),
    "payku": ("transaction", ("created_at",), ("amount",), ("status",)),
}


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _serialize(record: SourceRecord) -> dict[str, Any]:
    return {
        "id": str(record.id),
        "source": record.source,
        "resource_type": record.resource_type,
        "external_id": record.external_id,
        "payload": mask_account_fields(record.payload),
        "sync_context": record.sync_context,
        "first_seen_at": record.first_seen_at,
        "last_seen_at": record.last_seen_at,
    }


def _payload_value(payload: dict[str, Any], path: tuple[str, ...]) -> Any:
    value: Any = payload
    for key in path:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def _amount(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0


def _month(value: Any) -> tuple[int, int] | None:
    match = re.match(r"(\d{4})-(\d{2})", str(value or ""))
    if not match:
        return None
    year, month = (int(part) for part in match.groups())
    return (year, month) if 1 <= month <= 12 else None


def _ltv(arpu: float | None, churn_rate: float | None) -> float | None:
    """LTV = ARPU / churn; None si falta alguno o el churn es 0 (denominador 0)."""
    if arpu is None or not churn_rate:
        return None
    return round(arpu / (churn_rate / 100), 0)


def _general_transaction_status(status: Any) -> str:
    normalized = str(status or "").strip().lower()
    if normalized in {"pagado", "pago", "aceptado", "accepted", "paid", "success", "aprobada", "aceptada"}:
        return "Aceptadas"
    if normalized in {"rechazado", "rejected", "failed", "failure", "declined", "error", "rechazada"}:
        return "Rechazadas"
    return "Pendientes"


_dashboard_cache: dict[str, Any] = {}
_DASHBOARD_CACHE_TTL = 60  # seconds


def invalidate_dashboard_cache() -> None:
    _dashboard_cache.clear()


def _window_start_3m(today: date) -> date:
    """Inicio de la ventana '3 meses' de las alertas (criterio historico: dia 1 del mes menos 90 dias)."""
    return today.replace(day=1) - timedelta(days=90)


def _charge_stat_rows(
    db: Session, tch_controls: Any, tch_months: Any
) -> list[dict[str, Any]]:
    """Filas {channel, date, status, count} de CARGOS de todos los canales (VP, Toku, Payku por dia; TCH por mes)."""
    labels = {"virtualpos1": "VirtualPOS", "virtualpos2": "VirtualPOS", "toku": "Toku", "payku": "Payku"}
    day = func.substring(CCharge.charge_date, 1, 10)
    rows: list[dict[str, Any]] = [
        {"channel": labels[source], "date": d, "status": status, "count": int(count)}
        for source, d, status, count in db.execute(
            select(CCharge.source, day, CCharge.status, func.count())
            .where(CCharge.source.in_((*_VP_SRCS, "toku", "payku")), CCharge.charge_date.op("~")(r"^\d{4}-\d{2}"))
            .group_by(CCharge.source, day, CCharge.status)
        ).all()
    ]
    if tch_controls:
        for control in tch_controls:
            rows.append({"channel": "TCH", "date": control.period, "status": "ACEPTADA", "count": int(control.accepted_count)})
            rows.append({"channel": "TCH", "date": control.period, "status": "RECHAZADA", "count": int(control.rejected_count)})
    else:
        rows.extend(
            {"channel": "TCH", "date": period, "status": status, "count": int(count)}
            for period, status, count, _amount_total in tch_months
        )
    return rows


def _rejection_alerts(rows: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """Alertas de rechazo sobre CARGOS (misma definicion que las tarjetas; ver charge_stats).

    Global (ultimos 3 meses, todos los canales) primero, luego canal/mes. Sin meses futuros ni meses sin
    cargos evaluables. Forma del dict: sev/tipo/canal/detalle (+ `periodo` YYYY-MM en las de canal/mes).
    """
    alerts: list[dict[str, Any]] = []
    g = charge_rejection_stats(rows, today, since=_window_start_3m(today))
    if g["rate"] is not None and g["rate"] > 25:
        alerts.append({
            "sev": "alta" if g["rate"] > 40 else "media",
            "tipo": "Tasa de rechazo global elevada",
            "canal": "Consolidado",
            "detalle": (
                f"Últimos 3 meses: {fmt_pct(g['rate'])} de cargos rechazados "
                f"({g['rejected']} de {g['evaluable']} cargos pagados o rechazados, todos los canales)"
            ),
        })
    by_month = rejection_stats_by(
        rows, today, lambda r: (r["channel"], str(r["date"])[:7])
    )
    for (channel, period), s in sorted(by_month.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        if s["rate"] is not None and s["rate"] > 30:
            alerts.append({
                "sev": "alta" if s["rate"] > 50 else "media",
                "tipo": "Alta tasa de rechazo",
                "canal": channel,
                "periodo": period,
                "detalle": (
                    f"{period} · {channel}: {fmt_pct(s['rate'])} de cargos rechazados "
                    f"({s['rejected']} de {s['evaluable']} cargos pagados o rechazados)"
                ),
            })
    return alerts


def _general_dashboard(db: Session) -> dict[str, Any]:
    now = time.time()
    cached = _dashboard_cache.get("general")
    if cached and now - cached["ts"] < _DASHBOARD_CACHE_TTL:
        return cached["data"]  # type: ignore[return-value]
    data = _compute_general_dashboard(db)
    _dashboard_cache["general"] = {"data": data, "ts": now}
    return data


def _compute_general_dashboard(db: Session) -> dict[str, Any]:
    amount = case(
        (CPayment.amount.op("~")(r"^\d+(\.\d+)?$"), cast(CPayment.amount, Numeric)),
        else_=0,
    )
    tch_amount = case(
        (TchTransaction.amount.op("~")(r"^\d+(\.\d+)?$"), cast(TchTransaction.amount, Numeric)),
        else_=0,
    )
    subscription_amount = case(
        (CSub.amount.op("~")(r"^\d+(\.\d+)?$"), cast(CSub.amount, Numeric)),
        else_=0,
    )
    tch_subscription_amount = case(
        (TchSubscription.amount.op("~")(r"^\d+(\.\d+)?$"), cast(TchSubscription.amount, Numeric)),
        else_=0,
    )
    payment_period = func.substring(CPayment.payment_date, 1, 7)
    subscription_period = func.substring(CSub.suscription_date, 1, 7)
    tch_subscription_period = func.substring(TchSubscription.activation_date, 1, 7)

    # TK-13: Toku cuenta solo suscripciones «activas efectivas» (DEC-18; ver app/services/toku_active.py).
    toku_effective = EffectiveActive(db).filter(
        db.execute(select(CSub.external_id, CSub.status, CSub.amount).where(CSub.source == "toku")).all()
    )

    active_subscriptions = {
        "virtualpos": db.scalar(
            select(func.count()).select_from(CSub).where(
                CSub.source.in_(_VP_SRCS), func.lower(CSub.status) == "activa"
            )
        ) or 0,
        "toku": len(toku_effective),
        "payku": db.scalar(
            select(func.count()).select_from(CSub).where(
                CSub.source == "payku", func.lower(CSub.status) == "active"
            )
        ) or 0,
        "tch": db.scalar(
            select(func.count()).select_from(TchSubscription).where(TchSubscription.status == "VIGENTE")
        ) or 0,
    }
    tch_current_peso_equivalent = case(
        (TchSubscription.peso_equivalent.op("~")(r"^\d+(\.\d+)?$"), cast(TchSubscription.peso_equivalent, Numeric)),
        else_=0,
    )
    sub_amounts = {
        "virtualpos": float(db.scalar(
            select(func.coalesce(func.sum(subscription_amount), 0))
            .select_from(CSub)
            .where(CSub.source.in_(_VP_SRCS), func.lower(CSub.status) == "activa")
        ) or 0),
        "toku": float(sum(_amount(row.amount) for row in toku_effective)),
        "payku": float(db.scalar(
            select(func.coalesce(func.sum(subscription_amount), 0))
            .select_from(CSub)
            .where(CSub.source == "payku", func.lower(CSub.status) == "active")
        ) or 0),
        "tch": float(db.scalar(
            select(func.coalesce(func.sum(tch_current_peso_equivalent), 0))
            .select_from(TchSubscription)
            .where(TchSubscription.status == "VIGENTE")
        ) or 0),
    }
    clients = {
        "virtualpos": db.scalar(select(func.count()).select_from(CClient).where(CClient.source.in_(_VP_SRCS))) or 0,
        "toku": db.scalar(select(func.count()).select_from(CClient).where(CClient.source == "toku")) or 0,
        "payku": db.scalar(select(func.count()).select_from(CClient).where(CClient.source == "payku")) or 0,
        "tch": db.scalar(select(func.count()).select_from(TchClient)) or 0,
    }
    totals: Counter[str] = Counter()
    amounts: defaultdict[str, float] = defaultdict(float)
    by_source: dict[str, Counter[str]] = defaultdict(Counter)
    transaction_months: defaultdict[tuple[int, int, str], dict[str, float]] = defaultdict(
        lambda: {"count": 0, "amount": 0}
    )
    source_labels = {"virtualpos": "VirtualPOS", "virtualpos1": "VirtualPOS", "virtualpos2": "VirtualPOS", "toku": "Toku", "payku": "Payku", "tch": "TCH"}

    online_rows = db.execute(
        select(CPayment.source, CPayment.status, func.count(), func.coalesce(func.sum(amount), 0))
        .where(CPayment.source.in_((*_VP_SRCS, "toku", "payku")))
        .group_by(CPayment.source, CPayment.status)
    ).all()
    tch_controls = db.scalars(select(TchMonthlyCollection)).all()
    tch_rows = (
        [
            ("ACEPTADA", control.accepted_count, control.accepted_amount)
            for control in tch_controls
        ] + [
            ("RECHAZADA", control.rejected_count, control.rejected_amount)
            for control in tch_controls
        ]
        if tch_controls
        else db.execute(
            select(TchTransaction.status, func.count(), func.coalesce(func.sum(tch_amount), 0)).group_by(TchTransaction.status)
        ).all()
    )
    for source, status, count, total_amount in online_rows:
        label = source_labels[source]
        outcome = _general_transaction_status(status)
        totals[outcome] += count
        by_source[label][outcome] += count
        if outcome == "Aceptadas":
            amounts[label] += _amount(total_amount)
    for status, count, total_amount in tch_rows:
        outcome = _general_transaction_status(status)
        totals[outcome] += count
        by_source["TCH"][outcome] += count
        if outcome == "Aceptadas":
            amounts["TCH"] += _amount(total_amount)

    online_months = db.execute(
        select(CPayment.source, payment_period, CPayment.status, func.count(), func.coalesce(func.sum(amount), 0))
        .where(CPayment.source.in_((*_VP_SRCS, "toku", "payku")), CPayment.payment_date.op("~")(r"^\d{4}-\d{2}"))
        .group_by(CPayment.source, payment_period, CPayment.status)
    ).all()
    tch_months = (
        [
            (control.period, "ACEPTADA", control.accepted_count, control.accepted_amount)
            for control in tch_controls
        ] + [
            (control.period, "RECHAZADA", control.rejected_count, control.rejected_amount)
            for control in tch_controls
        ]
        if tch_controls
        else db.execute(
            select(TchTransaction.period, TchTransaction.status, func.count(), func.coalesce(func.sum(tch_amount), 0))
            .where(TchTransaction.period.op("~")(r"^\d{4}-\d{2}$"))
            .group_by(TchTransaction.period, TchTransaction.status)
        ).all()
    )
    for _source, period, status, count, total_amount in online_months:
        month = _month(period)
        if month:
            bucket = transaction_months[(*month, _general_transaction_status(status))]
            bucket["count"] += count
            if _general_transaction_status(status) == "Aceptadas":
                bucket["amount"] += _amount(total_amount)
    for period, status, count, total_amount in tch_months:
        month = _month(period)
        if month:
            bucket = transaction_months[(*month, _general_transaction_status(status))]
            bucket["count"] += count
            if _general_transaction_status(status) == "Aceptadas":
                bucket["amount"] += _amount(total_amount)

    activation_months: defaultdict[tuple[int, int, str], dict[str, float]] = defaultdict(lambda: {"count": 0, "amount": 0})
    online_activations = db.execute(
        select(CSub.source, subscription_period, func.count(), func.coalesce(func.sum(subscription_amount), 0))
        .where(CSub.source.in_((*_VP_SRCS, "toku", "payku")), CSub.suscription_date.op("~")(r"^\d{4}-\d{2}"))
        .group_by(CSub.source, subscription_period)
    ).all()
    tch_activations = db.execute(
        select(tch_subscription_period, func.count(), func.coalesce(func.sum(tch_subscription_amount), 0))
        .where(TchSubscription.activation_date.op("~")(r"^\d{4}-\d{2}"))
        .group_by(tch_subscription_period)
    ).all()
    for source, period, count, total_amount in online_activations:
        month = _month(period)
        if month:
            bucket = activation_months[(*month, source_labels[source])]
            bucket["count"] += count
            bucket["amount"] += _amount(total_amount)
    for period, count, total_amount in tch_activations:
        month = _month(period)
        if month:
            bucket = activation_months[(*month, "TCH")]
            bucket["count"] += count
            bucket["amount"] += _amount(total_amount)

    cancellation_period_col = func.substring(CSub.canceled_at, 1, 7)
    tch_cancellation_period_col = func.substring(TchSubscription.deletion_date, 1, 7)
    cancellation_months: defaultdict[tuple[int, int, str], dict[str, float]] = defaultdict(lambda: {"count": 0, "amount": 0})
    online_cancellations = db.execute(
        select(CSub.source, cancellation_period_col, func.count(), func.coalesce(func.sum(subscription_amount), 0))
        .where(CSub.source.in_((*_VP_SRCS, "toku", "payku")), CSub.canceled_at.op("~")(r"^\d{4}-\d{2}"))
        .group_by(CSub.source, cancellation_period_col)
    ).all()
    tch_cancellations = db.execute(
        select(tch_cancellation_period_col, func.count(), func.coalesce(func.sum(tch_current_peso_equivalent), 0))
        .where(TchSubscription.deletion_date.op("~")(r"^\d{4}-\d{2}"))
        .group_by(tch_cancellation_period_col)
    ).all()
    for source, period, count, total_amount in online_cancellations:
        month = _month(period)
        if month:
            bucket = cancellation_months[(*month, source_labels[source])]
            bucket["count"] += count
            bucket["amount"] += _amount(total_amount)
    for period, count, total_amount in tch_cancellations:
        month = _month(period)
        if month:
            bucket = cancellation_months[(*month, "TCH")]
            bucket["count"] += count
            bucket["amount"] += _amount(total_amount)

    today = rejected_month.now_chile().date()  # hora Chile (punto unico monkeypatcheable)

    # ── Deudas mensuales por canal (CCharge) ─────────────────────────────
    # VP-PAR-10: sin cobros futuros (fecha > hoy) ni cancelados/expirados/anulados, que no son deuda ni rechazo.
    charge_amount = case(
        (CCharge.amount.op("~")(r"^\d+(\.\d+)?$"), cast(CCharge.amount, Numeric)),
        else_=0,
    )
    charge_period_col = func.substring(CCharge.charge_date, 1, 7)
    # key = (year, month, channel, "pagada"|"rechazada")
    charge_months: defaultdict[tuple[int, int, str, str], dict[str, float]] = defaultdict(lambda: {"count": 0, "amount": 0})

    for source, period, raw_status, count, total_amount in db.execute(
        select(CCharge.source, charge_period_col, CCharge.status, func.count(), func.coalesce(func.sum(charge_amount), 0))
        .where(
            CCharge.source.in_((*_VP_SRCS, "toku", "payku")),
            CCharge.charge_date.op("~")(r"^\d{4}-\d{2}"),
            func.substring(CCharge.charge_date, 1, 10) <= today.isoformat(),
        )
        .group_by(CCharge.source, charge_period_col, CCharge.status)
    ).all():
        month = _month(period)
        # UI-28: solo pagados y rechazados (charge_stats); pendientes, cancelados y estados desconocidos no son
        # «rechazada» (antes todo lo que no era pagado caia en rechazada).
        outcome = charge_outcome(raw_status)
        if month and outcome in ("paid", "rejected"):
            cs = "pagada" if outcome == "paid" else "rechazada"
            charge_months[(*month, source_labels[source], cs)]["count"] += count
            charge_months[(*month, source_labels[source], cs)]["amount"] += _amount(total_amount)

    if tch_controls:
        for control in tch_controls:
            month = _month(control.period)
            if month:
                charge_months[(*month, "TCH", "pagada")]["count"] += control.accepted_count
                charge_months[(*month, "TCH", "pagada")]["amount"] += _amount(control.accepted_amount)
                charge_months[(*month, "TCH", "rechazada")]["count"] += control.rejected_count
                charge_months[(*month, "TCH", "rechazada")]["amount"] += _amount(control.rejected_amount)
    else:
        for period, raw_status, count, total_amount in tch_months:
            month = _month(period)
            outcome = charge_outcome(raw_status)
            if month and outcome in ("paid", "rejected"):
                cs = "pagada" if outcome == "paid" else "rechazada"
                charge_months[(*month, "TCH", cs)]["count"] += count
                charge_months[(*month, "TCH", cs)]["amount"] += _amount(total_amount)

    # ── Transacciones mensuales por canal (CPayment todas) ────────────────
    payment_months: defaultdict[tuple[int, int, str, str], dict[str, float]] = defaultdict(lambda: {"count": 0, "amount": 0})

    for source, period, raw_status, count, total_amount in online_months:
        outcome = charge_outcome(raw_status)  # misma clasificacion que los cargos (UI-28)
        if outcome in ("paid", "rejected"):
            month = _month(period)
            if month:
                cs = "pagada" if outcome == "paid" else "rechazada"
                payment_months[(*month, source_labels[source], cs)]["count"] += count
                payment_months[(*month, source_labels[source], cs)]["amount"] += _amount(total_amount)

    if tch_controls:
        for control in tch_controls:
            month = _month(control.period)
            if month:
                payment_months[(*month, "TCH", "pagada")]["count"] += control.accepted_count
                payment_months[(*month, "TCH", "pagada")]["amount"] += _amount(control.accepted_amount)
                payment_months[(*month, "TCH", "rechazada")]["count"] += control.rejected_count
                payment_months[(*month, "TCH", "rechazada")]["amount"] += _amount(control.rejected_amount)
    else:
        for period, raw_status, count, total_amount in tch_months:
            outcome = charge_outcome(raw_status)
            if outcome in ("paid", "rejected"):
                month = _month(period)
                if month:
                    cs = "pagada" if outcome == "paid" else "rechazada"
                    payment_months[(*month, "TCH", cs)]["count"] += count
                    payment_months[(*month, "TCH", cs)]["amount"] += _amount(total_amount)

    debts_monthly = [
        {"year": y, "month": m, "status": ch, "charge_status": cs, "count": int(v["count"]), "amount": round(v["amount"], 2)}
        for (y, m, ch, cs), v in sorted(charge_months.items())
    ]
    transactions_effective_monthly = [
        {"year": y, "month": m, "status": ch, "charge_status": cs, "count": int(v["count"]), "amount": round(v["amount"], 2)}
        for (y, m, ch, cs), v in sorted(payment_months.items())
    ]

    transactions_monthly = [
        {"year": year, "month": month, "status": status, "count": int(values["count"]), "amount": round(values["amount"], 2)}
        for (year, month, status), values in sorted(transaction_months.items())
    ]
    activations_monthly = [
        {"year": year, "month": month, "status": source, "count": int(values["count"]), "amount": round(values["amount"], 2)}
        for (year, month, source), values in sorted(activation_months.items())
    ]
    cancellations_monthly = [
        {"year": year, "month": month, "status": source, "count": int(values["count"]), "amount": round(values["amount"], 2)}
        for (year, month, source), values in sorted(cancellation_months.items())
    ]

    # ── Alertas operativas (calculadas desde datos ya cargados) ───────────
    dashboard_alerts: list[dict[str, Any]] = []

    # 1 y 3. Rechazo por canal/mes y global (3 meses): UNICA definicion sobre cargos (charge_stats),
    # la misma que usan las tarjetas de `transactions`. Sin meses futuros ni cancelados/expirados/anulados.
    # Nota (total de cargos entre pantallas): la alerta global suma TODOS los canales (VirtualPOS + Toku +
    # Payku + TCH) en una ventana de 3 meses, mientras el dashboard de VirtualPOS cuenta solo VP; una
    # diferencia de 1 cargo (1.458 vs 1.457) corresponde a un cargo de otro canal en la ventana.
    charge_stat_rows = _charge_stat_rows(db, tch_controls, tch_months)
    dashboard_alerts.extend(_rejection_alerts(charge_stat_rows, today))
    card_stats = charge_rejection_stats(charge_stat_rows, today)
    card_stats_3m = charge_rejection_stats(charge_stat_rows, today, since=_window_start_3m(today))

    # 2. Canal con saldo negativo en últimos 3 meses (bajas > altas)
    cutoff_3m = _window_start_3m(today)
    recent_act: defaultdict[str, int] = defaultdict(int)
    recent_can: defaultdict[str, int] = defaultdict(int)
    for (y, m, ch), v in activation_months.items():
        if date(y, m, 1) >= cutoff_3m:
            recent_act[ch] += int(v["count"])
    for (y, m, ch), v in cancellation_months.items():
        if date(y, m, 1) >= cutoff_3m:
            recent_can[ch] += int(v["count"])
    for ch in sorted(set(recent_act) | set(recent_can)):
        signups = recent_act[ch]
        cancellations = recent_can[ch]
        if cancellations > signups and cancellations > 0:
            dashboard_alerts.append({
                "sev": "media",
                "tipo": "Canal en declive",
                "canal": ch,
                "detalle": f"{ch}: {cancellations} bajas vs {signups} altas en los últimos 3 meses",
            })

    # ── Nuevos KPIs (EPIC-B) ─────────────────────────────────────────────────
    # Pendiente = estado EXPLICITAMENTE pendiente (pendiente/pending/procesando/processing, normalizado)
    # y con fecha de cobro <= hoy (Chile).
    # Antes se contaba todo lo que no fuera pagado/rechazado, y entraban cancelados y expirados.
    pending_payments: int = db.scalar(
        select(func.count()).select_from(CCharge).where(
            CCharge.source.in_((*_VP_SRCS, "toku", "payku")),
            func.lower(func.trim(CCharge.status)).in_(tuple(PENDING_DASHBOARD_STATES)),
            # Un cobro programado a futuro no es un pendiente por cobrar (VP-PAR-10).
            func.substring(CCharge.charge_date, 1, 10) <= today.isoformat(),
        )
    ) or 0

    thirty_days_ago = datetime.now(timezone.utc) - timedelta(days=30)
    sync_total: int = db.scalar(
        select(func.count()).select_from(SyncRun).where(
            SyncRun.started_at >= thirty_days_ago, SyncRun.is_channel_source())  # sin jobs de facturacion
    ) or 0
    sync_completed: int = db.scalar(
        select(func.count()).select_from(SyncRun).where(
            SyncRun.started_at >= thirty_days_ago, SyncRun.status == "completed", SyncRun.is_channel_source()
        )
    ) or 0
    sync_success_rate_pct: float | None = round(100 * sync_completed / sync_total, 1) if sync_total > 0 else None

    current_month_cancellations = sum(
        int(v["count"]) for (y, m, _ch), v in cancellation_months.items()
        if y == today.year and m == today.month
    )
    total_active = sum(active_subscriptions.values())
    # Bajas del mes actual (Chile) / suscripciones activas hoy; None sin base de activas.
    churn_rate_pct: float | None = (
        round(100 * current_month_cancellations / total_active, 1) if total_active > 0 else None
    )

    return {
        "clients": sum(clients.values()),
        "subscriptions": {"active": sum(active_subscriptions.values()), "amount": round(sum(sub_amounts.values()), 0)},
        "transactions": {
            # Universo CARGOS (fecha de cobro <= hoy Chile, sin cancelados/expirados/anulados); ver charge_stats.
            "total": card_stats["evaluable"],
            "accepted": card_stats["paid"],
            "rejected": card_stats["rejected"],
            "amount": round(sum(amounts.values()), 2),  # monto aceptado (pagos), sin cambios
            "rejection_rate_pct": card_stats["rate"],
            "rejection_rate_3m_pct": card_stats_3m["rate"],
            "basis_label": "cargos pagados o rechazados hasta hoy (sin cancelados, expirados ni meses futuros)",
        },
        "channels": [
            {"source": label, "clients": clients[key], "active_subscriptions": active_subscriptions[key], "accepted": by_source[label]["Aceptadas"], "amount": round(amounts[label], 2)}
            for key, label in (("virtualpos", "VirtualPOS"), ("toku", "Toku"), ("payku", "Payku"), ("tch", "TCH"))
        ],
        "years": sorted({entry["year"] for entry in transactions_monthly + activations_monthly + cancellations_monthly + debts_monthly + transactions_effective_monthly}, reverse=True),
        "transactions_monthly": transactions_monthly,
        "activations_monthly": activations_monthly,
        "cancellations_monthly": cancellations_monthly,
        "debts_monthly": debts_monthly,
        "transactions_effective_monthly": transactions_effective_monthly,
        "alerts": dashboard_alerts,
        "pending_payments": pending_payments,
        "pending_payments_label": "cargos pendientes (pendiente o procesando)",
        "sync_success_rate_pct": sync_success_rate_pct,
        "churn_rate_pct": churn_rate_pct,
        "churn_window_label": "bajas del mes actual ÷ suscripciones activas hoy",
    }


def _rut_key(value: Any) -> str:
    return "".join(character for character in str(value or "").upper() if character.isdigit() or character == "K")


def _portal(source: str) -> str:
    return {"virtualpos": "VirtualPOS", "virtualpos1": "VirtualPOS", "virtualpos2": "VirtualPOS", "toku": "Toku", "payku": "Payku", "tch": "TCH"}[source]


MemberFilterField = Literal["all", "rut", "name", "last_name", "platform", "email", "phone"]
MemberChannel = Literal["virtualpos", "toku", "payku", "tch"]
MemberStatus = Literal["active", "inactive"]
_MEMBER_CHANNEL_LABEL = {"virtualpos": "VirtualPOS", "toku": "Toku", "payku": "Payku", "tch": "TCH"}


def _rut_key_sql(column: Any) -> Any:
    """`_rut_key` en SQL: solo digitos y K, en mayusculas."""
    return func.regexp_replace(func.upper(func.coalesce(column, "")), "[^0-9K]", "", "g")


def _portal_sql(source: Any) -> Any:
    return case(
        (source.like("virtualpos%"), "VirtualPOS"), (source == "toku", "Toku"), (source == "payku", "Payku"),
        (source == "tch", "TCH"), else_=source,
    )


def _like_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _general_clients_stmt(
    query: str | None, filter_field: str, channel: str | None = None, status: str | None = None,
) -> Any:
    """Socios agrupados por RUT normalizado (UX-10, transitorio): consulta SQL, sin cargar las tablas en memoria.

    Mismas reglas que la version anterior en memoria: clientes centralizados con RUT y clientes TCH, agrupados por
    `_rut_key`; «activo en» = suscripcion activa/active (o VIGENTE en TCH) ligada por el RUT de la suscripcion o por
    el cliente. Nombre y apellido: el primero no vacio de cada grupo. El RUT no esta verificado entre canales (ADR-001).
    """
    c_key = _rut_key_sql(CClient.social_id)
    t_key = _rut_key_sql(TchClient.rut)
    base = select(
        c_key.label("key"), CClient.social_id.label("rut"), func.coalesce(CClient.first_name, "").label("first_name"),
        func.coalesce(CClient.last_name, "").label("last_name"), CClient.email.label("email"),
        CClient.phone_number.label("phone"), _portal_sql(CClient.source).label("portal"), literal(0).label("prio"),
        cast(CClient.id, String).label("ord"),
    ).where(CClient.social_id.isnot(None), c_key != "").union_all(
        select(
            t_key, TchClient.rut, func.coalesce(TchClient.name, ""), func.coalesce(TchClient.last_name, ""),
            TchClient.email, TchClient.phone, literal("TCH"), literal(1), cast(TchClient.id, String),
        ).where(t_key != "")
    ).subquery("base")

    client = aliased(CClient)
    sub_key = func.coalesce(func.nullif(_rut_key_sql(CSub.client_social_id), ""), _rut_key_sql(client.social_id))
    active = select(sub_key.label("key"), _portal_sql(CSub.source).label("portal")).select_from(CSub).outerjoin(
        client, and_(client.source == CSub.source, client.external_id == CSub.client_external_id, client.social_id.isnot(None)),
    ).where(func.lower(func.coalesce(CSub.status, "")).in_(("activa", "active"))).union_all(
        select(_rut_key_sql(TchSubscription.client_rut), literal("TCH")).where(TchSubscription.status == "VIGENTE")
    ).subquery("active_raw")
    active_by_key = select(
        active.c.key, postgresql.array_agg(func.distinct(active.c.portal)).label("active_origins"),
    ).where(active.c.key.isnot(None), active.c.key != "").group_by(active.c.key).subquery("active_by_key")

    first_name = func.min(func.nullif(base.c.first_name, ""))
    last_name = func.min(func.nullif(base.c.last_name, ""))
    grouped = select(
        base.c.key,
        postgresql.array_agg(postgresql.aggregate_order_by(base.c.rut, base.c.prio, base.c.ord))[1].label("rut"),
        func.coalesce(first_name, "").label("first_name"),
        func.coalesce(last_name, "").label("last_name"),
        postgresql.array_agg(func.distinct(base.c.portal)).label("origins"),
        func.coalesce(func.string_agg(func.distinct(base.c.email), " "), "").label("emails"),
        func.coalesce(func.string_agg(func.distinct(base.c.phone), " "), "").label("phones"),
    ).group_by(base.c.key).subquery("grouped")

    full_name = func.trim(func.concat(grouped.c.first_name, " ", grouped.c.last_name))
    active_origins = func.coalesce(active_by_key.c.active_origins, postgresql.array([], type_=String))
    stmt = select(
        grouped.c.key, grouped.c.rut, full_name.label("name"), grouped.c.origins, active_origins.label("active_origins"),
    ).select_from(grouped).outerjoin(active_by_key, active_by_key.c.key == grouped.c.key)

    needle = (query or "").strip()
    if needle:
        rut_needle = _rut_key(needle)
        pattern = f"%{_like_escape(needle.lower())}%"
        values = {
            "name": func.lower(full_name),
            "last_name": func.lower(grouped.c.last_name),
            "platform": func.lower(func.array_to_string(grouped.c.origins, " ")),
            "email": func.lower(grouped.c.emails),
            "phone": func.lower(grouped.c.phones),
        }
        rut_cond = grouped.c.key.like(f"%{rut_needle}%") if rut_needle else literal(False)
        if filter_field == "all":
            stmt = stmt.where(or_(rut_cond, *[value.like(pattern, escape="\\") for value in values.values()]))
        elif filter_field == "rut":
            stmt = stmt.where(rut_cond)
        else:
            stmt = stmt.where(values[filter_field].like(pattern, escape="\\"))
    if channel:
        stmt = stmt.where(literal(_MEMBER_CHANNEL_LABEL[channel]) == func.any(grouped.c.origins))
    if status == "active":
        stmt = stmt.where(func.cardinality(active_origins) > 0)
    elif status == "inactive":
        stmt = stmt.where(func.cardinality(active_origins) == 0)
    sort_name = func.lower(func.coalesce(func.nullif(full_name, ""), grouped.c.rut))
    return stmt.order_by(sort_name, grouped.c.key)


def _member_item(row: Any) -> dict[str, Any]:
    return {"rut": row.rut, "name": row.name, "origins": sorted(row.origins or []), "active_origins": sorted(row.active_origins or [])}


def _general_clients_page(
    db: Session, query: str | None, filter_field: str, offset: int, limit: int,
    channel: str | None = None, status: str | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Una pagina de Socios paginada EN SQL (COUNT + OFFSET/LIMIT)."""
    stmt = _general_clients_stmt(query, filter_field, channel, status)
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = db.execute(stmt.offset(offset).limit(limit)).all()
    return [_member_item(row) for row in rows], total


def _general_clients(
    db: Session,
    query: str | None = None,
    filter_field: Literal["all", "rut", "name", "last_name", "platform", "email", "phone"] = "all",
) -> list[dict[str, Any]]:
    """Lista completa (sin paginar) de Socios; misma consulta SQL que la pagina. Se mantiene por compatibilidad."""
    return [_member_item(row) for row in db.execute(_general_clients_stmt(query, filter_field)).all()]


_ACTIVE_STATUSES = {"activa", "activo", "active", "vigente"}
_PAID_STATUSES_GEN = {"pagado", "pago", "aceptado", "aceptada", "accepted", "paid", "success", "aprobado", "aprobada", "cobrado", "cobrada"}


def _secondary_status(status: str, last_paid: str | None) -> str:
    if str(status).lower() not in _ACTIVE_STATUSES:
        return "inactiva"
    if not last_paid:
        return "Nunca Cobrado"
    try:
        paid_date = date.fromisoformat(last_paid[:10])
        six_months_ago = datetime.now(tz=timezone.utc).date() - timedelta(days=182)
        return "incobrable" if paid_date <= six_months_ago else "cobrable"
    except (ValueError, TypeError):
        return "Nunca Cobrado"


def _general_subscriptions(
    db: Session,
    query: str | None = None,
    filter_field: Literal["all", "id", "rut", "client", "platform", "status"] = "all",
) -> list[dict[str, Any]]:
    def is_excluded(subscription: CSub | TchSubscription) -> bool:
        status = str(subscription.status).upper()
        if isinstance(subscription, CSub):
            return (
                (subscription.source.startswith("virtualpos") and status == "SUSCRIPCION_FALLIDA")
                or (subscription.source == "payku" and status == "REGISTER")
                or (subscription.source == "tch" and status == "RECHAZADA")
            )
        return status == "RECHAZADA"

    # ── Pre-computar última fecha cobrada por suscripción ──────────────────────
    # VP + Toku usan CCharge con subscription_external_id
    charge_rows = db.execute(
        select(
            CCharge.source,
            CCharge.subscription_external_id,
            func.max(CCharge.charge_date).label("last_date"),
        )
        .where(
            CCharge.subscription_external_id.isnot(None),
            func.lower(CCharge.status).in_(_PAID_STATUSES_GEN),
        )
        .group_by(CCharge.source, CCharge.subscription_external_id)
    ).all()
    charge_last_paid: dict[tuple[str, str], str] = {
        (r.source, r.subscription_external_id): r.last_date
        for r in charge_rows
        if r.last_date
    }

    # Payku usa tabla canal p_transactions que tiene subscription_id directo
    payku_rows = db.execute(
        select(
            PkTx.subscription_id,
            func.max(PkTx.created_at_api).label("last_date"),
        )
        .where(
            PkTx.subscription_id.isnot(None),
            func.lower(PkTx.status) == "success",
        )
        .group_by(PkTx.subscription_id)
    ).all()
    payku_last_paid: dict[str, str] = {
        r.subscription_id: r.last_date
        for r in payku_rows
        if r.last_date
    }

    # TCH agrupa por numero_ficha
    tch_rows = db.execute(
        select(
            TchTransaction.file_number,
            func.max(TchTransaction.charge_date).label("last_date"),
        )
        .where(func.lower(TchTransaction.status).in_(_PAID_STATUSES_GEN))
        .group_by(TchTransaction.file_number)
    ).all()
    tch_last_paid: dict[int, str] = {
        r.file_number: r.last_date
        for r in tch_rows
        if r.last_date
    }

    client_data = {
        (client.source, client.external_id): {
            "rut": client.social_id or "",
            "client": " ".join(part for part in (client.first_name, client.last_name) if part),
        }
        for client in db.scalars(select(CClient))
    }
    tch_client_data = {
        _rut_key(client.rut): " ".join(part for part in (client.name, client.last_name) if part)
        for client in db.scalars(select(TchClient))
    }

    items = []
    for subscription in db.scalars(select(CSub)):
        if is_excluded(subscription):
            continue
        src = subscription.source
        last_paid = (
            payku_last_paid.get(subscription.external_id)
            if src == "payku"
            else charge_last_paid.get((src, subscription.external_id))
        )
        status = subscription.status or ""
        items.append({
            "id": subscription.external_id,
            "platform": _portal(src),
            "rut": subscription.client_social_id or client_data.get((src, subscription.client_external_id or ""), {}).get("rut", ""),
            "client": client_data.get((src, subscription.client_external_id or ""), {}).get("client", ""),
            "status": status,
            "started_at": subscription.suscription_date,
            "ended_at": subscription.canceled_at,
            "amount": subscription.amount,
            "currency": subscription.currency,
            "last_paid_date": last_paid,
            "secondary_status": _secondary_status(status, last_paid),
        })

    for subscription in db.scalars(select(TchSubscription)):
        if is_excluded(subscription):
            continue
        last_paid = tch_last_paid.get(subscription.file_number)
        status = subscription.status
        items.append({
            "id": str(subscription.file_number),
            "platform": "TCH",
            "rut": subscription.client_rut or "",
            "client": tch_client_data.get(_rut_key(subscription.client_rut), ""),
            "status": status,
            "started_at": subscription.activation_date,
            "ended_at": subscription.deletion_date or subscription.rejection_date,
            "amount": subscription.peso_equivalent or subscription.amount,
            "currency": "CLP",
            "last_paid_date": last_paid,
            "secondary_status": _secondary_status(status, last_paid),
        })

    needle = (query or "").strip().lower()
    rut_needle = _rut_key(query)

    def matches(item: dict[str, Any]) -> bool:
        if not needle:
            return True
        values = {name: str(item[name]).lower() for name in ("id", "client", "platform", "status")}
        if filter_field == "all":
            return (rut_needle and rut_needle in _rut_key(item["rut"])) or any(needle in value for value in values.values())
        if filter_field == "rut":
            return bool(rut_needle and rut_needle in _rut_key(item["rut"]))
        return needle in values[filter_field]

    return sorted((item for item in items if matches(item)), key=lambda item: (item["client"] or item["id"]).lower())


def _member_exists(db: Session, rut: str) -> bool:
    key = _rut_key(rut)
    if not key:
        return False
    found = db.scalar(select(CClient.id).where(CClient.social_id.isnot(None), _rut_key_sql(CClient.social_id) == key).limit(1))
    return found is not None or db.scalar(select(TchClient.id).where(_rut_key_sql(TchClient.rut) == key).limit(1)) is not None


def _channel(source: str) -> str:
    return "virtualpos" if source.startswith("virtualpos") else source


# Permiso que habilita ver correo y telefono de cada canal en la ficha del socio (el mismo de su listado de clientes).
_CONTACT_PERMISSIONS = {
    "virtualpos": "virtualpos.clients.view", "toku": "toku.customers.view", "payku": "payku.clients.view", "tch": "tch.clientes.view",
}


def _contact_channels(user: User) -> set[str] | None:
    """Canales cuyo contacto puede ver el usuario; None = sin restriccion (handlers llamados directo en pruebas)."""
    if not isinstance(user, User):
        return None
    codes = permission_codes(user)
    return {channel for channel, code in _CONTACT_PERMISSIONS.items() if code in codes}


def _member_last_paid(db: Session, subscriptions: list[Any], charges: list[Any], tch_transactions: list[Any]) -> dict[tuple[str, str], str]:
    """Ultimo cobro pagado por suscripcion, con la misma fuente por canal que el listado de Suscripciones."""
    dates = [
        ((item.source, item.subscription_external_id), item.charge_date)
        for item in charges
        if item.source not in {"payku", "tch"} and (item.status or "").lower() in _PAID_STATUSES_GEN
    ]
    dates += [(("tch", str(item.file_number)), item.charge_date) for item in tch_transactions if (item.status or "").lower() in _PAID_STATUSES_GEN]
    payku_ids = [item.external_id for item in subscriptions if item.source == "payku"]
    if payku_ids:
        dates += [
            (("payku", subscription_id), paid_at)
            for subscription_id, paid_at in db.execute(
                select(PkTx.subscription_id, func.max(PkTx.created_at_api))
                .where(PkTx.subscription_id.in_(payku_ids), func.lower(PkTx.status) == "success")
                .group_by(PkTx.subscription_id)
            )
        ]
    latest: dict[tuple[str, str], str] = {}
    for key, value in dates:
        if value and str(value) > latest.get(key, ""):
            latest[key] = str(value)
    return latest


def _general_client_detail(db: Session, rut: str, contact_channels: set[str] | None = None) -> dict[str, Any]:
    """Ficha de Socio por RUT normalizado con paneles por canal; filtra EN SQL (antes recorria todas las tablas).

    `contact_channels` limita de que canales se entrega correo y telefono (None = todos).
    """
    key = _rut_key(rut)
    clients = db.scalars(select(CClient).where(_rut_key_sql(CClient.social_id) == key)).all() if key else []
    tch_clients = db.scalars(select(TchClient).where(_rut_key_sql(TchClient.rut) == key)).all() if key else []
    client_ids = {(item.source, item.external_id) for item in clients}
    by_client = [and_(CSub.source == source, CSub.client_external_id == external_id) for source, external_id in client_ids]
    sub_filter = or_(_rut_key_sql(CSub.client_social_id) == key, *by_client) if key else None
    subscriptions = db.scalars(select(CSub).where(sub_filter)).all() if sub_filter is not None else []
    tch_subscriptions = db.scalars(select(TchSubscription).where(_rut_key_sql(TchSubscription.client_rut) == key)).all() if key else []
    subscription_ids = {(item.source, item.external_id) for item in subscriptions}
    charge_filters = [and_(CCharge.source == source, CCharge.client_external_id == external_id) for source, external_id in client_ids]
    charge_filters += [and_(CCharge.source == source, CCharge.subscription_external_id == external_id) for source, external_id in subscription_ids]
    payment_filters = [and_(CPayment.source == source, CPayment.client_external_id == external_id) for source, external_id in client_ids]
    charges = db.scalars(select(CCharge).where(or_(*charge_filters))).all() if charge_filters else []
    payments = db.scalars(select(CPayment).where(or_(*payment_filters))).all() if payment_filters else []
    file_numbers = [item.file_number for item in tch_subscriptions]
    tch_transactions = db.scalars(select(TchTransaction).where(TchTransaction.file_number.in_(file_numbers))).all() if file_numbers else []
    # TCH tambien se consolida en las tablas centralizadas: se omite la copia de lo que ya aporta su tabla propia.
    tch_ruts, tch_files = {item.rut for item in tch_clients}, {str(number) for number in file_numbers}
    clients = [item for item in clients if item.source != "tch" or item.external_id not in tch_ruts]
    subscriptions = [item for item in subscriptions if item.source != "tch" or item.external_id not in tch_files]
    last_paid = _member_last_paid(db, subscriptions, charges, tch_transactions)

    def contact(source: str, email: str | None, phone: str | None) -> dict[str, str | None]:
        allowed = contact_channels is None or source in contact_channels
        return {"email": (email or "").strip() or None if allowed else None, "phone": (phone or "").strip() or None if allowed else None}

    return {
        "rut": rut,
        "clients": [
            {"portal": _portal(item.source), "id_cliente": str(item.id), "external_id": item.external_id, **contact(_channel(item.source), item.email, item.phone_number)}
            for item in clients
        ] + [
            {"portal": "TCH", "id_cliente": str(item.id), "external_id": item.rut, **contact("tch", item.email, item.phone)}
            for item in tch_clients
        ],
        "subscriptions": [
            {"portal": _portal(item.source), "id_subscription": str(item.id), "external_id": item.external_id, "status": item.status,
             "secondary_status": _secondary_status(item.status or "", last_paid.get((item.source, item.external_id)))}
            for item in subscriptions
        ] + [
            {"portal": "TCH", "id_subscription": str(item.id), "external_id": str(item.file_number), "status": item.status,
             "secondary_status": _secondary_status(item.status or "", last_paid.get(("tch", str(item.file_number))))}
            for item in tch_subscriptions
        ],
        "charges": [{"portal": _portal(item.source), "id_cargo": str(item.id), "external_id": item.external_id, "status": item.status, "amount": item.amount} for item in charges],
        "transactions": [
            {"portal": _portal(item.source), "id_transaccion": str(item.id), "external_id": item.external_id, "status": item.status, "amount": item.amount}
            for item in payments
        ] + [
            {"portal": "TCH", "id_transaccion": str(item.id), "external_id": str(item.file_number), "status": item.status, "amount": item.amount}
            for item in tch_transactions
        ],
    }


def _staging_filter(source: str, resource_type: str, filter_field: str, query: str):
    payload = SourceRecord.payload
    fields = {
        "virtualpos": {
            "client": {
                "uuid": func.coalesce(payload["uuid"].astext, SourceRecord.external_id),
                "social_id": payload["social_id"].astext,
                "name": func.concat_ws(" ", payload["first_name"].astext, payload["last_name"].astext),
                "email": payload["email"].astext,
                "phone_number": payload["phone_number"].astext,
                "status": payload["status"].astext,
            },
            "plan": {
                "id": func.coalesce(payload["id"].astext, SourceRecord.external_id),
                "name": payload["name"].astext,
                "amount": payload["amount"].astext,
                "automatic_renewal": payload["automatic_renewal"].astext,
                "is_active": payload["is_active"].astext,
                "show_in_terminal": payload["show_in_terminal"].astext,
            },
            "subscription": {
                "id": func.coalesce(payload["id"].astext, SourceRecord.external_id),
                "status": payload["status"].astext,
                "social_id": payload["client"]["social_id"].astext,
                "amount": payload["amount"].astext,
                "suscription_date": payload["suscription_date"].astext,
                "canceled_at": payload["canceled_at"].astext,
            },
            "charge": {
                "id": func.coalesce(payload["id"].astext, SourceRecord.external_id),
                "status": payload["status"].astext,
                "social_id": payload["client"]["social_id"].astext,
                "amount": payload["amount"].astext,
                "charge_date": payload["charge_date"].astext,
            },
            "payment": {
                "uuid": func.coalesce(payload["order"]["uuid"].astext, SourceRecord.external_id),
                "status": payload["order"]["status"].astext,
                "social_id": payload["client"]["social_id"].astext,
                "amount": payload["order"]["amount"].astext,
                "authorized_at": payload["order"]["authorized_at"].astext,
            },
        },
        "toku": {
            "customer": {
                "id": func.coalesce(payload["id"].astext, SourceRecord.external_id),
                "government_id": payload["government_id"].astext,
                "name": payload["name"].astext,
                "mail": func.coalesce(payload["mail"].astext, payload["email"].astext),
                "phone_number": payload["phone_number"].astext,
            },
            "subscription": {
                "id": func.coalesce(payload["id"].astext, SourceRecord.external_id),
                "customer": func.coalesce(payload["customer"]["id"].astext, payload["customer"].astext),
                "amount": payload["amount"].astext,
                "status": payload["status"].astext,
                "anchor": payload["anchor"].astext,
                "end_date": payload["end_date"].astext,
            },
            "payment_method": {
                "id": func.coalesce(payload["id"].astext, SourceRecord.external_id),
                "status": payload["status"].astext,
                "created_at": payload["created_at"].astext,
                "bank_name": payload["bank_name"].astext,
                "card_type": payload["card_type"].astext,
                "customer_id": payload["customer_id"].astext,
                "external_id": SourceRecord.external_id,
                "subscription_ids": payload["subscription_ids"].astext,
            },
            "invoice": {
                "id": func.coalesce(payload["id"].astext, SourceRecord.external_id),
                "customer": func.coalesce(payload["customer"]["id"].astext, payload["customer"].astext),
                "subscription": func.coalesce(payload["subscription"]["id"].astext, payload["subscription"].astext),
                "amount": payload["amount"].astext,
                "is_paid": payload["is_paid"].astext,
                "status": payload["status"].astext,
                "due_date": payload["due_date"].astext,
            },
            "transaction": {
                "id": func.coalesce(payload["id"].astext, SourceRecord.external_id),
                "customer_id": payload["customer_id"].astext,
                "subscription_id": payload["subscription_id"].astext,
                "amount": payload["amount"].astext,
                "transaction_date": payload["transaction_date"].astext,
            },
        },
        "payku": {
            "client": {
                "id": func.coalesce(payload["id"].astext, SourceRecord.external_id),
                "rut": payload["rut"].astext,
                "name": func.coalesce(func.concat_ws(" ", payload["first_name"].astext, payload["last_name"].astext), payload["name"].astext),
                "email": payload["email"].astext,
                "phone": payload["phone"].astext,
            },
            "plan": {"id": func.coalesce(payload["id"].astext, SourceRecord.external_id), "status": payload["status"].astext, "name": payload["name"].astext},
            "subscription": {
                "id": func.coalesce(payload["id"].astext, SourceRecord.external_id),
                "status": payload["status"].astext,
                "rut": payload["client"]["rut"].astext,
                "start": payload["start"].astext,
                "end": payload["end"].astext,
            },
            "transaction": {
                "id": func.coalesce(payload["id"].astext, SourceRecord.external_id),
                "status": payload["status"].astext,
                "subscriptions": payload["subscriptions"].astext,
                "amount": payload["amount"].astext,
                "created_at": payload["created_at"].astext,
            },
        },
    }
    field = fields.get(source, {}).get(resource_type, {}).get(filter_field)
    if field is None:
        raise HTTPException(status_code=422, detail={"code": "invalid_filter_field", "message": "Campo de filtro no válido."})
    normalized_query = query.strip().lower()
    if filter_field in {"automatic_renewal", "is_active", "show_in_terminal", "is_paid"}:
        if normalized_query in {"activo", "activa", "true", "t", "1", "si", "sí"}:
            return cast(field, String).ilike("%true%") | cast(field, String).ilike("%t%")
        if normalized_query in {"inactivo", "inactiva", "false", "f", "0", "no"}:
            return cast(field, String).ilike("%false%") | cast(field, String).ilike("%f%")
    return cast(field, String).ilike(f"%{query.strip()}%")


def _record_order(source: str, resource_type: str):
    if source == "virtualpos" and resource_type == "charge":
        return (SourceRecord.payload["charge_date"].astext.desc().nullslast(), SourceRecord.last_seen_at.desc())
    if source == "virtualpos" and resource_type == "payment":
        return (SourceRecord.payload["order"]["authorized_at"].astext.desc().nullslast(), SourceRecord.last_seen_at.desc())
    return (SourceRecord.last_seen_at.desc(),)


_PAID_KW  = {"pagad", "aceptad", "accepted", "paid", "success", "cobrad", "aprobad"}
_FAIL_KW  = {"rechazad", "rejected", "fail", "unpaid", "failed"}


def _channel_alerts(
    charges: list[dict[str, Any]],
    activation: list[dict[str, Any]],
    churn: list[dict[str, Any]],
    kpis: dict[str, Any] | None = None,
    channel: str = "Canal",
) -> list[dict[str, Any]]:
    """Genera alertas operativas desde series mensuales ya calculadas."""
    alerts: list[dict[str, Any]] = []

    # 1. Saldo negativo (bajas > altas en un mes)
    act_map: defaultdict[tuple[int, int], int] = defaultdict(int)
    churn_map: defaultdict[tuple[int, int], int] = defaultdict(int)
    for entry in activation:
        act_map[(int(entry["year"]), int(entry["month"]))] += int(entry.get("count", 0))
    for entry in churn:
        churn_map[(int(entry["year"]), int(entry["month"]))] += int(entry.get("count", 0))
    for ym in sorted(set(act_map) | set(churn_map)):
        signups, cancellations = act_map[ym], churn_map[ym]
        if cancellations > signups and cancellations > 0:
            y, m = ym
            alerts.append({
                "sev": "media",
                "tipo": "Saldo negativo de suscripciones",
                "canal": channel,
                "detalle": f"{y}-{m:02d}: {cancellations} bajas vs {signups} altas",
            })

    # 2. Churn rate elevado (el texto dice QUE mide cada canal: ver `churn_window_label`)
    if kpis:
        cr = kpis.get("churn_rate")
        if isinstance(cr, (int, float)) and cr > 10:
            window = kpis.get("churn_window_label") or "ventana no especificada"
            alerts.insert(0, {
                "sev": "alta" if cr > 20 else "media",
                "tipo": "Churn rate elevado",
                "canal": channel,
                "detalle": f"Tasa de abandono ({window}): {fmt_pct(float(cr))} de bajas — supera umbral operativo",
            })

    return alerts


def _compute_churn_rate_series(subs_list: list) -> list[dict[str, Any]]:
    """Churn rate mensual desde una lista de objetos CSub (usa columnas centralizadas)."""
    activation_by_month: defaultdict[tuple[int, int], int] = defaultdict(int)
    churn_by_month: defaultdict[tuple[int, int], int] = defaultdict(int)
    for s in subs_list:
        if str(s.status or "").upper() == "SUSCRIPCION_FALLIDA":
            continue
        m = _month(s.suscription_date)
        if m:
            activation_by_month[m] += 1
        if s.canceled_at:
            m = _month(s.canceled_at)
            if m:
                churn_by_month[m] += 1
    all_months = sorted(set(list(activation_by_month.keys()) + list(churn_by_month.keys())))
    cum_active = 0
    series: list[dict[str, Any]] = []
    for month in all_months:
        activated = activation_by_month.get(month, 0)
        cancelled = churn_by_month.get(month, 0)
        rate = round(cancelled / cum_active * 100, 1) if cum_active > 0 else 0.0
        series.append({"year": month[0], "month": month[1], "rate": rate})
        cum_active = max(0, cum_active + activated - cancelled)
    return series


def _vp_centralized_alerts(
    db: Session,
    sources: list[str],
    paid_statuses: tuple,
    active_sub_ids: set[str],
    recently_paid_ids: set[str],
) -> list[dict[str, Any]]:
    """Alertas operativas de nivel centralizado para VirtualPOS.

    Recibe sets precomputados para evitar queries duplicadas con _vp_centralized_dashboard.
    """
    alerts: list[dict[str, Any]] = []
    today = rejected_month.now_chile().date()  # hora Chile; cobros futuros fuera (VP-PAR-10)

    # 1. Suscripciones activas sin cobro exitoso en los últimos 6 meses (sin queries extra)
    collectible_active = recently_paid_ids & active_sub_ids
    no_recent_count = len(active_sub_ids) - len(collectible_active)
    if no_recent_count > 0 and active_sub_ids:
        pct = round(100 * no_recent_count / len(active_sub_ids), 1)
        alerts.append({
            "id": "sin-cobro-reciente",
            "sev": "alta" if pct > 40 else "media" if pct > 20 else "baja",
            "tipo": "Sin cobro reciente",
            "canal": "VirtualPOS",
            "detalle": f"{no_recent_count} suscripción(es) activa(s) ({pct}%) sin cobro exitoso en los últimos 6 meses",
        })

    # 2. Racha de rechazos: suscripciones activas con 2+ últimos cobros rechazados (JOIN, últimos 90 días)
    if active_sub_ids:
        three_months_ago = str(today - timedelta(days=91))
        reject_kw = {"rechazad", "rejected", "fail", "unpaid"}
        streak_rows = db.execute(
            select(CCharge.subscription_external_id, CCharge.status)
            .select_from(CCharge)
            .join(
                CSub,
                and_(
                    CSub.source.in_(sources),
                    CSub.external_id == CCharge.subscription_external_id,
                    func.lower(CSub.status) == "activa",
                ),
            )
            .where(
                CCharge.source.in_(sources),
                CCharge.charge_date >= three_months_ago,
                func.substring(CCharge.charge_date, 1, 10) <= today.isoformat(),
            )
            .order_by(CCharge.subscription_external_id, CCharge.charge_date.desc().nullslast())
        ).all()
        last_charges: defaultdict[str, list[str]] = defaultdict(list)
        for sub_id, status in streak_rows:
            if charge_outcome(status) == "excluded":  # un cancelado/expirado/anulado no es un intento de cobro
                continue
            if len(last_charges[sub_id]) < 3:
                last_charges[sub_id].append(str(status or "").lower())
        streak_count = sum(
            1 for statuses in last_charges.values()
            if len(statuses) >= 2 and all(any(k in s for k in reject_kw) for s in statuses)
        )
        if streak_count > 0:
            alerts.append({
                "id": "racha-rechazos",
                "sev": "alta" if streak_count > 20 else "media",
                "tipo": "Racha de rechazos",
                "canal": "VirtualPOS",
                "detalle": f"{streak_count} suscripción(es) activa(s) con 2+ cobros rechazados consecutivos (últimos 3 meses)",
            })

    # 3. Suscripciones fallidas (deduplicadas por RUT; un intento repetido del mismo
    #    donante no infla el conteo)
    failed_ruts_rows = db.execute(
        select(CSub.client_social_id).where(
            CSub.source.in_(sources),
            func.upper(CSub.status) == "SUSCRIPCION_FALLIDA",
        )
    ).scalars().all()
    unique_failed_ruts = {r for r in failed_ruts_rows if r}
    without_rut_failed = sum(1 for r in failed_ruts_rows if not r)
    failed_count = len(unique_failed_ruts) + without_rut_failed
    if failed_count > 0:
        alerts.append({
            "id": "suscripciones-fallidas",
            "sev": "media" if failed_count > 5 else "baja",
            "tipo": "Suscripciones fallidas",
            "canal": "VirtualPOS",
            "detalle": f"{failed_count} persona(s) con suscripción fallida (sin duplicar intentos repetidos)",
        })

    # 4. Clientes con múltiples suscripciones activas simultáneas
    multi_rows = db.execute(
        select(CSub.client_social_id, func.count().label("n"))
        .where(CSub.source.in_(sources), func.lower(CSub.status) == "activa", CSub.client_social_id.isnot(None))
        .group_by(CSub.client_social_id)
        .having(func.count() > 1)
    ).all()
    multi_count = len(multi_rows)
    if multi_count > 0:
        alerts.append({
            "sev": "baja",
            "tipo": "Múltiples suscripciones activas",
            "canal": "VirtualPOS",
            "detalle": f"{multi_count} cliente(s) con 2 o más suscripciones activas simultáneamente",
        })

    return sorted(alerts, key=lambda a: {"alta": 0, "media": 1, "baja": 2}.get(a["sev"], 3))


_REJECTED_TX_STATUSES = REJECTED_TX_STATUSES


def _rejected_current_month(
    rows: list[dict[str, Any]], statuses: set[str] | None = None
) -> dict[str, Any]:
    """Cobros rechazados del mes actual (hora Chile); ver app.services.rejected_month."""
    return rejected_current_month(rows, statuses)


def _vp_extended_data(records: list[SourceRecord]) -> dict[str, Any]:
    today = rejected_month.now_chile().date()  # hora Chile; los cobros futuros no entran (VP-PAR-10)
    charges_monthly: dict[tuple[int, int], dict[str, dict[str, float]]] = defaultdict(
        lambda: defaultdict(lambda: {"count": 0.0, "amount": 0.0})
    )
    payments_monthly: dict[tuple[int, int], dict[str, dict[str, float]]] = defaultdict(
        lambda: defaultdict(lambda: {"count": 0.0, "amount": 0.0})
    )
    activation_by_month: dict[tuple[int, int], dict[str, dict[str, float]]] = defaultdict(
        lambda: defaultdict(lambda: {"count": 0.0, "amount": 0.0})
    )
    churn_by_month: dict[tuple[int, int], dict[str, float]] = defaultdict(lambda: {"count": 0.0, "amount": 0.0})
    rejected_monthly: dict[tuple[int, int], dict[str, dict[str, float]]] = defaultdict(
        lambda: defaultdict(lambda: {"count": 0.0, "amount": 0.0})
    )
    _rejected_statuses = {"rechazado", "rejected", "failed", "failure", "declined", "error"}
    _card_terms = ("tarjeta", "card", "cuenta bloqueada", "account blocked", "bloquead", "vencid", "expired")
    mrr = 0.0
    active_subs = 0
    active_ruts: set[str] = set()

    for record in records:
        rtype = record.resource_type
        payload = record.payload

        if rtype == "charge":
            month = _month(payload.get("charge_date"))
            if month and not is_future_charge(payload.get("charge_date"), today):
                status = str(payload.get("status", "sin_estado")).upper()
                charges_monthly[month][status]["count"] += 1
                charges_monthly[month][status]["amount"] += _amount(payload.get("amount"))
                if status.lower() in _rejected_statuses:
                    rejected_obj = payload.get("rejected_object") if isinstance(payload.get("rejected_object"), dict) else {}
                    code = str(rejected_obj.get("code") or "")
                    reason = str(rejected_obj.get("message") or payload.get("razon_rechazo") or payload.get("reason") or payload.get("rejection_reason") or "")
                    combined = f"{code} {reason}".lower()
                    bucket = "Cambio de tarjeta" if any(t in combined for t in _card_terms) else "Reintento"
                    rejected_monthly[month][bucket]["count"] += 1
                    rejected_monthly[month][bucket]["amount"] += _amount(payload.get("amount"))

        elif rtype == "payment":
            month = _month(_payload_value(payload, ("order", "authorized_at")))
            if month:
                status = str(_payload_value(payload, ("order", "status")) or "sin_estado").upper()
                payments_monthly[month][status]["count"] += 1
                payments_monthly[month][status]["amount"] += _amount(_payload_value(payload, ("order", "amount")))

        elif rtype == "subscription":
            status = str(payload.get("status", "")).upper()
            # Monto vigente (ultimo cobro) cuando el llamador lo inyecta; si no, el monto de la suscripcion.
            current_amount = payload.get("monto_vigente")
            amount = _amount(current_amount if current_amount is not None else payload.get("amount"))

            if status != "SUSCRIPCION_FALLIDA":
                start = payload.get("suscription_date") or payload.get("created")
                month = _month(start)
                if month:
                    activation_by_month[month][status or "SIN_ESTADO"]["count"] += 1
                    activation_by_month[month][status or "SIN_ESTADO"]["amount"] += amount

                canceled_at = payload.get("canceled_at")
                if canceled_at:
                    month = _month(canceled_at)
                    if month:
                        churn_by_month[month]["count"] += 1
                        churn_by_month[month]["amount"] += amount

            if status == "ACTIVA":
                mrr += amount
                active_subs += 1
                social_id = (
                    _payload_value(payload, ("client", "social_id"))
                    or payload.get("social_id")
                )
                if social_id:
                    active_ruts.add(str(social_id))

    active_clients = len(active_ruts) or active_subs  # sin piso artificial: 0 activos = 0 clientes
    arpu = round(mrr / active_clients, 0) if active_clients else None

    # Churn rate mensual: usa conteo acumulado de activos como denominador proxy
    all_months = sorted(set(list(activation_by_month.keys()) + list(churn_by_month.keys())))
    cum_active = 0
    churn_rate_monthly_series: list[dict[str, Any]] = []
    active_subs_monthly_series: list[dict[str, Any]] = []
    for month in all_months:
        activated = sum(int(v["count"]) for v in activation_by_month.get(month, {}).values())
        cancelled = int(churn_by_month.get(month, {}).get("count", 0))
        monthly_rate = round(cancelled / cum_active * 100, 1) if cum_active > 0 else 0.0
        churn_rate_monthly_series.append({"year": month[0], "month": month[1], "rate": monthly_rate})
        cum_active = max(0, cum_active + activated - cancelled)
        active_subs_monthly_series.append({"year": month[0], "month": month[1], "count": cum_active})

    # KPI churn unificado (DEC-37/D31, L6-DASH): bajas / socios al cierre del mes anterior del ULTIMO MES CERRADO con
    # dato (Chile). None si no hay base (ninguna suscripcion con alta) o ningun mes cerrado en la serie.
    has_base = any(int(v["count"]) for by_status in activation_by_month.values() for v in by_status.values())
    churn_rate, _churn_period, churn_label = closed_month_churn(churn_rate_monthly_series, has_base=has_base)
    ltv = _ltv(arpu, churn_rate)

    def _flatten_by_status(data: dict) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for (year, month), statuses in sorted(data.items()):
            for status, vals in sorted(statuses.items()):
                rows.append({
                    "year": year, "month": month, "status": status,
                    "count": int(vals["count"]), "amount": round(vals["amount"], 2),
                })
        return rows

    def _flatten_series(data: dict) -> list[dict[str, Any]]:
        return [
            {"year": year, "month": month, "count": int(vals["count"]), "amount": round(vals["amount"], 2)}
            for (year, month), vals in sorted(data.items())
        ]

    kpis = {
        "mrr": round(mrr, 0),
        "active_subscribers": active_subs,
        "active_clients": active_clients,
        "arpu": arpu,
        "churn_rate": churn_rate,
        "churn_window_label": churn_label,
        "ltv": ltv,
    }
    ch_flat   = _flatten_by_status(charges_monthly)
    act_flat  = _flatten_by_status(activation_by_month)
    churn_flat = _flatten_series(churn_by_month)
    rejected_flat = _flatten_by_status(rejected_monthly)
    kpis["rejected_charges"] = _rejected_current_month(rejected_flat)
    return {
        "kpis": kpis,
        "churn_window_label": kpis["churn_window_label"],
        "charges_monthly": ch_flat,
        "rejected_charges_monthly": rejected_flat,
        "payments_monthly": _flatten_by_status(payments_monthly),
        "activation_monthly": act_flat,
        "churn_monthly": churn_flat,
        "churn_rate_monthly": churn_rate_monthly_series,
        "active_subs_monthly": active_subs_monthly_series,
        "alerts": _channel_alerts(ch_flat, act_flat, churn_flat, kpis, "VirtualPOS"),
    }


def _toku_extended_data(records: list[SourceRecord]) -> dict[str, Any]:
    invoices_monthly: dict[tuple[int, int], dict[str, dict[str, float]]] = defaultdict(
        lambda: defaultdict(lambda: {"count": 0.0, "amount": 0.0})
    )
    transactions_monthly: dict[tuple[int, int], dict[str, dict[str, float]]] = defaultdict(
        lambda: defaultdict(lambda: {"count": 0.0, "amount": 0.0})
    )
    activation_by_month: dict[tuple[int, int], dict[str, dict[str, float]]] = defaultdict(
        lambda: defaultdict(lambda: {"count": 0.0, "amount": 0.0})
    )
    churn_by_month: dict[tuple[int, int], dict[str, float]] = defaultdict(lambda: {"count": 0.0, "amount": 0.0})
    mrr = 0.0
    active_subs = 0
    active_customers: set[str] = set()

    for record in records:
        rtype = record.resource_type
        payload = record.payload

        if rtype == "invoice":
            month = _month(payload.get("due_date"))
            if month:
                status = str(payload.get("status") or ("PAGADO" if payload.get("is_paid") else "PENDIENTE")).upper()
                invoices_monthly[month][status]["count"] += 1
                invoices_monthly[month][status]["amount"] += _amount(payload.get("amount"))

        elif rtype == "transaction":
            month = _month(payload.get("transaction_date"))
            if month:
                status = str(payload.get("status") or "SIN_ESTADO").upper()
                transactions_monthly[month][status]["count"] += 1
                transactions_monthly[month][status]["amount"] += _amount(payload.get("amount"))

        elif rtype == "subscription":
            status = str(payload.get("status", "")).lower()
            amount = _amount(payload.get("amount"))

            anchor = payload.get("anchor")
            month = _month(anchor)
            if month:
                activation_by_month[month][status.upper() or "SIN_ESTADO"]["count"] += 1
                activation_by_month[month][status.upper() or "SIN_ESTADO"]["amount"] += amount

            end_date = payload.get("end_date")
            if end_date:
                month = _month(end_date)
                if month:
                    churn_by_month[month]["count"] += 1
                    churn_by_month[month]["amount"] += amount

            if status in ("active", "activa", "activo"):
                mrr += amount
                active_subs += 1
                customer = payload.get("customer")
                customer_id = _relationship_id(customer)
                if customer_id:
                    active_customers.add(customer_id)

    active_clients = len(active_customers) or active_subs  # sin piso artificial
    arpu = round(mrr / active_clients, 0) if active_clients else None
    total_subs = sum(1 for r in records if r.resource_type == "subscription")
    # El churn (DEC-37) se calcula mas abajo, desde la serie mensual, con la definicion unificada.
    churn_rate: float | None = None
    ltv: float | None = None

    def _flatten_by_status(data: dict) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for (year, month), statuses in sorted(data.items()):
            for status, vals in sorted(statuses.items()):
                rows.append({
                    "year": year, "month": month, "status": status,
                    "count": int(vals["count"]), "amount": round(vals["amount"], 2),
                })
        return rows

    def _flatten_series(data: dict) -> list[dict[str, Any]]:
        return [
            {"year": year, "month": month, "count": int(vals["count"]), "amount": round(vals["amount"], 2)}
            for (year, month), vals in sorted(data.items())
        ]

    kpis = {
        "mrr": round(mrr, 0),
        "active_subscribers": active_subs,
        "active_clients": active_clients,
        "arpu": arpu,
        "churn_rate": churn_rate,
        "churn_window_label": CHURN_WINDOW_LABEL,
        "ltv": ltv,
    }
    inv_flat   = _flatten_by_status(invoices_monthly)
    act_flat   = _flatten_by_status(activation_by_month)
    churn_flat = _flatten_series(churn_by_month)
    kpis["rejected_charges"] = _rejected_current_month(
        _flatten_by_status(transactions_monthly), _REJECTED_TX_STATUSES
    )

    # Suscripciones activas acumulativas por mes (para gráfico Transacciones vs Suscripciones)
    all_months_toku = sorted(set(list(activation_by_month.keys()) + list(churn_by_month.keys())))
    cum_active_toku = 0
    active_subs_monthly_toku: list[dict[str, Any]] = []
    for _ym in all_months_toku:
        activated = sum(int(v["count"]) for v in activation_by_month.get(_ym, {}).values())
        cancelled = int(churn_by_month.get(_ym, {}).get("count", 0))
        cum_active_toku = max(0, cum_active_toku + activated - cancelled)
        active_subs_monthly_toku.append({"year": _ym[0], "month": _ym[1], "count": cum_active_toku})

    churn_rate_monthly_toku: list[dict[str, Any]] = []
    for entry in active_subs_monthly_toku:
        month = (entry["year"], entry["month"])
        cancelled = int(churn_by_month.get(month, {}).get("count", 0))
        active_at_start = entry["count"] - sum(
            int(values["count"]) for values in activation_by_month.get(month, {}).values()
        ) + cancelled
        churn_rate_monthly_toku.append({
            "year": entry["year"],
            "month": entry["month"],
            "rate": round(100 * cancelled / active_at_start, 1) if active_at_start > 0 else 0.0,
        })

    kpis["churn_rate"], _, kpis["churn_window_label"] = closed_month_churn(
        churn_rate_monthly_toku, has_base=total_subs > 0
    )
    kpis["ltv"] = _ltv(arpu, kpis["churn_rate"])

    tx_flat = _flatten_by_status(transactions_monthly)
    return {
        "kpis": kpis,
        "churn_window_label": kpis["churn_window_label"],
        "invoices_monthly": inv_flat,
        "payments_monthly": tx_flat,
        "transactions_monthly": tx_flat,
        "activation_monthly": act_flat,
        "churn_monthly": churn_flat,
        "active_subs_monthly": active_subs_monthly_toku,
        "churn_rate_monthly": churn_rate_monthly_toku,
        "alerts": _channel_alerts(tx_flat, act_flat, churn_flat, kpis, "Toku"),
    }


def _payku_last_success_by_sub(
    active_sub_ids: set[str], tx_rows: list[dict[str, Any]]
) -> dict[str, float]:
    """Monto de la ultima transaccion success de cada suscripcion activa (determinista)."""
    best: dict[str, tuple[tuple[bool, str, str], float]] = {}
    for row in tx_rows:
        sub_id = row.get("subscription_id")
        if sub_id not in active_sub_ids or str(row.get("status", "")).lower() != "success":
            continue
        created = row.get("created_at")
        # Sin fecha (None) es siempre la mas antigua; desempate estable por external_id.
        key = (created is not None, str(created or ""), str(row.get("external_id") or ""))
        if sub_id not in best or key >= best[sub_id][0]:
            best[sub_id] = (key, _amount(row.get("amount")))
    return {sub_id: amount for sub_id, (_, amount) in best.items()}


def _payku_mrr_from_last_success(
    active_sub_ids: set[str], tx_rows: list[dict[str, Any]]
) -> float:
    """MRR = suma del monto de la ultima transaccion success de cada suscripcion activa."""
    # Activa sin ninguna transaccion success: no suma (criterio conservador).
    return sum(_payku_last_success_by_sub(active_sub_ids, tx_rows).values())


def _payku_extended_data(
    records: list[SourceRecord], sub_tx_rows: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    transactions_monthly: dict[tuple[int, int], dict[str, dict[str, float]]] = defaultdict(
        lambda: defaultdict(lambda: {"count": 0.0, "amount": 0.0})
    )
    activation_by_month: dict[tuple[int, int], dict[str, dict[str, float]]] = defaultdict(
        lambda: defaultdict(lambda: {"count": 0.0, "amount": 0.0})
    )
    churn_by_month: dict[tuple[int, int], dict[str, dict[str, float]]] = defaultdict(
        lambda: defaultdict(lambda: {"count": 0.0, "amount": 0.0})
    )
    mrr = 0.0
    active_subs = 0
    active_ruts: set[str] = set()
    active_sub_ids: set[str] = set()
    active_sub_rut: dict[str, str] = {}

    for record in records:
        rtype = record.resource_type
        payload = record.payload

        if rtype == "transaction":
            month = _month(payload.get("created_at"))
            if month:
                status = str(payload.get("status", "sin_estado")).upper()
                transactions_monthly[month][status]["count"] += 1
                transactions_monthly[month][status]["amount"] += _amount(payload.get("amount"))

        elif rtype == "subscription":
            status = str(payload.get("status", "")).lower()

            start = payload.get("start")
            # `register` = inscripcion de tarjeta nunca completada: no es un alta (igual que el resumen, L6-DASH).
            month = _month(start) if status != "register" else None
            if month:
                activation_by_month[month][status.upper() or "SIN_ESTADO"]["count"] += 1
                activation_by_month[month][status.upper() or "SIN_ESTADO"]["amount"] += _amount(payload.get("amount"))

            end = payload.get("end")
            if end and status in CANCELLATION_STATES["payku"]:
                month = _month(end)
                if month:
                    churn_by_month[month][status.upper()]["count"] += 1
                    churn_by_month[month][status.upper()]["amount"] += _amount(payload.get("amount"))

            if status in ("active", "activa", "activo"):
                active_subs += 1
                if sub_tx_rows is None:
                    mrr += _amount(payload.get("amount"))
                elif payload.get("id") is not None:
                    active_sub_ids.add(str(payload["id"]))
                rut = _payload_value(payload, ("client", "rut")) or payload.get("rut")
                if rut:
                    active_ruts.add(str(rut))
                    if payload.get("id") is not None:
                        active_sub_rut[str(payload["id"])] = str(rut)

    if sub_tx_rows is not None:
        last_success = _payku_last_success_by_sub(active_sub_ids, sub_tx_rows)
        mrr = sum(last_success.values())
        # ARPU: el denominador son solo las suscripciones que aportan al MRR (con success), igual que el numerador.
        active_ruts = {active_sub_rut[sid] for sid in last_success if sid in active_sub_rut}
        arpu_subs = len(last_success)
    else:
        arpu_subs = active_subs
    # Sin piso `or 1`: con 0 suscripciones activas el recuento de clientes es 0 (antes el subtexto de la
    # tarjeta ARPU decia '1 cliente con subs activas' sin ninguna activa).
    active_clients = len(active_ruts) or arpu_subs
    arpu = round(mrr / active_clients, 0) if active_clients else None
    total_subs = sum(1 for r in records if r.resource_type == "subscription")
    # El churn (DEC-37) se calcula mas abajo, desde la serie mensual, con la definicion unificada.
    churn_rate: float | None = None
    ltv: float | None = None

    def _flatten_by_status(data: dict) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for (year, month), statuses in sorted(data.items()):
            for status, vals in sorted(statuses.items()):
                rows.append({
                    "year": year, "month": month, "status": status,
                    "count": int(vals["count"]), "amount": round(vals["amount"], 2),
                })
        return rows

    def _flatten_series(data: dict) -> list[dict[str, Any]]:
        return [
            {"year": year, "month": month, "count": int(vals["count"]), "amount": round(vals["amount"], 2)}
            for (year, month), vals in sorted(data.items())
        ]

    kpis = {
        "mrr": round(mrr, 0),
        "active_subscribers": active_subs,
        "active_clients": active_clients,
        "arpu": arpu,
        "churn_rate": churn_rate,
        "churn_window_label": CHURN_WINDOW_LABEL,
        "ltv": ltv,
    }
    tx_flat   = _flatten_by_status(transactions_monthly)
    act_flat  = _flatten_by_status(activation_by_month)
    churn_flat = _flatten_by_status(churn_by_month)
    kpis["rejected_charges"] = _rejected_current_month(tx_flat, _REJECTED_TX_STATUSES)
    all_months_payku = sorted(set(activation_by_month) | set(churn_by_month))
    active_subs_monthly_payku: list[dict[str, Any]] = []
    churn_rate_monthly_payku: list[dict[str, Any]] = []
    active_count = 0
    for month in all_months_payku:
        activated = sum(int(values["count"]) for values in activation_by_month.get(month, {}).values())
        cancelled = sum(int(values["count"]) for values in churn_by_month.get(month, {}).values())
        churn_rate_monthly_payku.append({
            "year": month[0],
            "month": month[1],
            "rate": round(100 * cancelled / active_count, 1) if active_count > 0 else 0.0,
        })
        active_count = max(0, active_count + activated - cancelled)
        active_subs_monthly_payku.append({"year": month[0], "month": month[1], "count": active_count})
    kpis["churn_rate"], _, kpis["churn_window_label"] = closed_month_churn(
        churn_rate_monthly_payku, has_base=total_subs > 0
    )
    kpis["ltv"] = _ltv(arpu, kpis["churn_rate"])

    return {
        "kpis": kpis,
        "churn_window_label": kpis["churn_window_label"],
        "transactions_monthly": tx_flat,
        "activation_monthly": act_flat,
        "churn_monthly": churn_flat,
        "active_subs_monthly": active_subs_monthly_payku,
        "churn_rate_monthly": churn_rate_monthly_payku,
        "alerts": _channel_alerts(tx_flat, act_flat, churn_flat, kpis, "Payku"),
    }


# ── Canonical VirtualPOS helpers ─────────────────────────────────────────────

_VP_SRCS = ("virtualpos1", "virtualpos2")
_VP_MODEL: dict[str, Any] = {
    "client": CClient,
    "plan": CPlan,
    "subscription": CSub,
    "charge": CCharge,
    "payment": CPayment,
}


def _require_source_access(user: User, source: str, resource_type: str | None = None) -> None:
    # Unit tests call handlers directly; HTTP requests always receive a resolved user dependency.
    if not isinstance(user, User):
        return
    try:
        required = source_permission(source, resource_type)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail={"code": "provider_resource_not_found", "message": "Recurso del proveedor no encontrado."}) from exc
    if required not in permission_codes(user):
        raise HTTPException(status_code=403, detail={"code": "permission_denied", "message": "No tienes permiso para realizar esta acción."})


def _permitted_related(user: User, source: str, related: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(user, User):
        return related
    codes = permission_codes(user)
    return [
        group
        for group in related
        if source_permission(source, group["resource_type"]) in codes
    ]
_TOKU_MODEL: dict[str, Any] = {
    "customer": CClient,
    "payment_method": CPaymentMethod,
    "subscription": CSub,
    "invoice": CCharge,
    "transaction": CPayment,
}
_PAYKU_MODEL: dict[str, Any] = {
    "client": CClient,
    "plan": CPlan,
    "subscription": CSub,
    "transaction": CPayment,
}


def _vp_src(source: str) -> list[str]:
    return [source] if source in _VP_SRCS else list(_VP_SRCS)


def _cstg(record: Any, rtype: str, extra: dict | None = None) -> dict[str, Any]:
    payload = dict(record.raw_payload or {})
    if rtype == "client" and getattr(record, "private_note", None):
        payload["private_note"] = record.private_note
    if rtype == "charge" and getattr(record, "subscription_external_id", None):
        payload["subscription_id"] = record.subscription_external_id
    result: dict[str, Any] = {
        "id": str(record.id),
        "source": record.source,
        "resource_type": rtype,
        "external_id": record.external_id,
        "payload": mask_account_fields(payload),  # d199 R1: nunca la cuenta bancaria completa
        "sync_context": {},
        "first_seen_at": None,
        "last_seen_at": str(record.updated_at) if record.updated_at else None,
    }
    if extra:
        result.update(extra)
    return result


def _add_rejection_text(db: Session, data: dict[str, Any], charge: CCharge) -> None:
    """Ficha de cobro (d143): agrega «Motivo de rechazo» en texto con la misma regla que la vista de Cobros."""
    text_value = charge_rejection_text(db, charge.source, charge.external_id, charge.status)
    if text_value:
        data["payload"][REJECTION_DETAIL_FIELD] = text_value


def _vp_plan_id(subscription: CSub) -> str | None:
    raw = subscription.raw_payload or {}
    plan_id = subscription.plan_external_id or raw.get("plan_id")
    return str(plan_id) if plan_id is not None else None


def _vp_client_maps(db: Session, subscriptions: list[CSub]) -> tuple[dict[tuple[str, str], CClient], dict[tuple[str, str], CClient]]:
    sources = {subscription.source for subscription in subscriptions}
    external_ids = {subscription.client_external_id for subscription in subscriptions if subscription.client_external_id}
    social_ids = {subscription.client_social_id for subscription in subscriptions if subscription.client_social_id}
    if not sources or not (external_ids or social_ids):
        return {}, {}
    clients = db.scalars(
        select(CClient).where(
            CClient.source.in_(sources),
            or_(CClient.external_id.in_(external_ids), CClient.social_id.in_(social_ids)),
        )
    ).all()
    return (
        {(client.source, client.external_id): client for client in clients},
        {(client.source, client.social_id): client for client in clients if client.social_id},
    )


def _vp_subscription_client_values(subscription: CSub, client: CClient | None) -> tuple[str, str]:
    if client:
        name = " ".join(part for part in [client.first_name, client.last_name] if part)
        return name or "Sin dato", client.social_id or subscription.client_social_id or "Sin dato"
    raw_client = (subscription.raw_payload or {}).get("client", {})
    name = " ".join(
        part
        for part in [raw_client.get("first_name"), raw_client.get("last_name"), raw_client.get("name")]
        if part
    )
    return name or "Sin dato", subscription.client_social_id or raw_client.get("social_id") or "Sin dato"


def _vp_client_payments(db: Session, sources: tuple[str, ...] | list[str], social_id: str | None) -> list[CPayment]:
    if not social_id:
        return []
    return db.scalars(
        select(CPayment)
        .where(
            CPayment.source.in_(sources),
            CPayment.raw_payload["client"]["social_id"].astext == social_id,
        )
        .order_by(CPayment.payment_date.desc().nullslast(), CPayment.updated_at.desc())
        .limit(200)
    ).all()


def _vp_related_extras(db: Session, records: list[Any], resource_type: str) -> dict[tuple[str, str], dict[str, str]]:
    """Enriches VP records from provider-scoped identifiers already stored in staging."""
    if not records:
        return {}
    if resource_type == "plan":
        sources = {plan.source for plan in records}
        plan_ids = {plan.external_id for plan in records}
        subscriptions = db.scalars(
            select(CSub).where(
                CSub.source.in_(sources),
                func.coalesce(CSub.plan_external_id, CSub.raw_payload["plan_id"].astext).in_(plan_ids),
            )
        ).all()
        enrichment = _sub_enrichment(db, subscriptions)
        counts: dict[tuple[str, str], dict[str, int]] = defaultdict(
            lambda: {"subscription_count": 0, "active_subscription_count": 0, "cobrable_subscription_count": 0}
        )
        for subscription in subscriptions:
            plan_id = _vp_plan_id(subscription)
            if not plan_id or (subscription.status or "").upper() == "SUSCRIPCION_FALLIDA":
                continue
            values = counts[(subscription.source, plan_id)]
            values["subscription_count"] += 1
            if (subscription.status or "").lower() in _ACTIVE_STATUSES:
                values["active_subscription_count"] += 1
            if enrichment.get((subscription.source, subscription.external_id), {}).get("secondary_status") == "cobrable":
                values["cobrable_subscription_count"] += 1
        return {key: values for key, values in counts.items()}

    sources = {record.source for record in records}
    if resource_type == "charge":
        subscription_ids = {record.subscription_external_id for record in records if record.subscription_external_id}
        record_keys = {(record.source, record.external_id): record.subscription_external_id for record in records if record.subscription_external_id}
    else:
        payment_ids = {record.external_id for record in records}
        matched_charges = db.scalars(
            select(CCharge).where(
                CCharge.source.in_(sources),
                CCharge.raw_payload["payment"]["order"]["uuid"].astext.in_(payment_ids),
            )
        ).all()
        matched_by_payment: dict[tuple[str, str], list[CCharge]] = defaultdict(list)
        for charge in matched_charges:
            payment_id = str((charge.raw_payload or {}).get("payment", {}).get("order", {}).get("uuid"))
            matched_by_payment[(charge.source, payment_id)].append(charge)
        record_keys = {
            key: charges[0].subscription_external_id
            for key, charges in matched_by_payment.items()
            if len(charges) == 1
        }
        subscription_ids = {subscription_id for subscription_id in record_keys.values() if subscription_id}
    subscriptions = db.scalars(
        select(CSub).where(CSub.source.in_(sources), CSub.external_id.in_(subscription_ids))
    ).all() if subscription_ids else []
    subscription_map = {(subscription.source, subscription.external_id): subscription for subscription in subscriptions}
    plan_ids = {plan_id for subscription in subscriptions if (plan_id := _vp_plan_id(subscription))}
    plans = db.scalars(
        select(CPlan).where(CPlan.source.in_(sources), CPlan.external_id.in_(plan_ids))
    ).all() if plan_ids else []
    plan_map = {(plan.source, plan.external_id): plan for plan in plans}
    clients_by_id, clients_by_social_id = _vp_client_maps(db, subscriptions)
    direct_client_ids = {getattr(record, "client_external_id", None) for record in records} - {None}
    direct_social_ids = {
        (getattr(record, "raw_payload", None) or {}).get("client", {}).get("social_id")
        for record in records
    } - {None}
    direct_clients = db.scalars(
        select(CClient).where(
            CClient.source.in_(sources),
            or_(CClient.external_id.in_(direct_client_ids), CClient.social_id.in_(direct_social_ids)),
        )
    ).all() if direct_client_ids or direct_social_ids else []
    direct_clients_by_id = {(client.source, client.external_id): client for client in direct_clients}
    direct_clients_by_social_id = {
        (client.source, client.social_id): client for client in direct_clients if client.social_id
    }
    result: dict[tuple[str, str], dict[str, str]] = {}
    for record in records:
        subscription_id = record_keys.get((record.source, record.external_id))
        subscription = subscription_map.get((record.source, subscription_id)) if subscription_id else None
        client = (
            clients_by_id.get((record.source, subscription.client_external_id or ""))
            or clients_by_social_id.get((record.source, subscription.client_social_id or ""))
            if subscription
            else None
        )
        raw = record.raw_payload or {}
        client = client or direct_clients_by_id.get((record.source, getattr(record, "client_external_id", "") or "")) or direct_clients_by_social_id.get((record.source, raw.get("client", {}).get("social_id", "")))
        if subscription is None:
            if client:
                result[(record.source, record.external_id)] = {
                    "client_name": " ".join(part for part in [client.first_name, client.last_name] if part) or "Sin dato",
                    "client_social_id": client.social_id or "Sin dato",
                }
            continue
        plan_id = _vp_plan_id(subscription)
        client_name, client_social_id = _vp_subscription_client_values(subscription, client)
        result[(record.source, record.external_id)] = {
            "subscription_id": subscription.external_id,
            "plan_name": plan_map.get((record.source, plan_id)).name if plan_id and plan_map.get((record.source, plan_id)) else "Sin plan",
            "client_name": client_name,
            "client_social_id": client_social_id,
        }
    return result


def _vp_subscription_detail_data(db: Session, subscription: CSub | None) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    if subscription is None:
        return None, None
    plan_id = _vp_plan_id(subscription)
    plan = db.scalar(
        select(CPlan).where(CPlan.source == subscription.source, CPlan.external_id == plan_id)
    ) if plan_id else None
    clients_by_id, clients_by_social_id = _vp_client_maps(db, [subscription])
    client = clients_by_id.get((subscription.source, subscription.client_external_id or "")) or clients_by_social_id.get((subscription.source, subscription.client_social_id or ""))
    data = _cstg(subscription, "subscription", _sub_enrichment(db, [subscription]).get((subscription.source, subscription.external_id)))
    if plan:
        data["plan_name"] = plan.name or plan.external_id
    return data, _cstg(client, "client") if client else None


def _vp_direct_client_data(db: Session, record: CCharge | CPayment) -> dict[str, Any] | None:
    raw = record.raw_payload or {}
    client_id = record.client_external_id
    social_id = raw.get("client", {}).get("social_id")
    if not client_id and not social_id:
        return None
    client = db.scalar(
        select(CClient).where(
            CClient.source == record.source,
            or_(CClient.external_id == client_id, CClient.social_id == social_id),
        )
    )
    return _cstg(client, "client") if client else None


def _sub_enrichment(db: Session, records: list[Any], source_hint: str = "") -> dict[tuple[str, str], dict]:
    """Calcula {(source, external_id): {last_paid_date, secondary_status}} para suscripciones."""
    if not records:
        return {}
    is_payku = source_hint == "payku" or (records and getattr(records[0], "source", "") == "payku")
    if is_payku:
        sub_ids = [r.external_id for r in records]
        rows = db.execute(
            select(PkTx.subscription_id, func.max(PkTx.created_at_api).label("last_date"))
            .where(PkTx.subscription_id.in_(sub_ids), func.lower(PkTx.status) == "success")
            .group_by(PkTx.subscription_id)
        ).all()
        last_paid_map = {r.subscription_id: r.last_date for r in rows if r.last_date}
        return {
            ("payku", r.external_id): {
                "last_paid_date": last_paid_map.get(r.external_id),
                "secondary_status": _secondary_status(r.status or "", last_paid_map.get(r.external_id)),
            }
            for r in records
        }
    is_toku = source_hint == "toku" or (records and getattr(records[0], "source", "") == "toku")
    if is_toku:
        sub_ids = {r.external_id for r in records}
        last_paid_map: dict[str, str] = {}
        transactions = db.scalars(
            select(CPayment).where(CPayment.source == "toku", func.lower(CPayment.status) == "success")
        )
        for transaction in transactions:
            if not transaction.payment_date:
                continue
            for subscription_id in _toku_transaction_subscription_ids(transaction):
                if subscription_id in sub_ids and transaction.payment_date > last_paid_map.get(subscription_id, ""):
                    last_paid_map[subscription_id] = transaction.payment_date
        return {
            ("toku", record.external_id): {
                "last_paid_date": last_paid_map.get(record.external_id),
                "secondary_status": _secondary_status(record.status or "", last_paid_map.get(record.external_id)),
            }
            for record in records
        }
    sub_ids = [r.external_id for r in records]
    rows = db.execute(
        select(CCharge.source, CCharge.subscription_external_id, func.max(CCharge.charge_date).label("last_date"))
        .where(
            CCharge.subscription_external_id.in_(sub_ids),
            func.lower(CCharge.status).in_(_PAID_STATUSES_GEN),
        )
        .group_by(CCharge.source, CCharge.subscription_external_id)
    ).all()
    charge_map = {(r.source, r.subscription_external_id): r.last_date for r in rows if r.last_date}
    return {
        (r.source, r.external_id): {
            "last_paid_date": charge_map.get((r.source, r.external_id)),
            "secondary_status": _secondary_status(r.status or "", charge_map.get((r.source, r.external_id))),
        }
        for r in records
    }


def _vp_charge_subscription_field(model: Any, raw: Any):
    materialized = getattr(model, "subscription_external_id", None)
    return func.coalesce(materialized, raw["suscription_id"].astext) if materialized is not None else raw["suscription_id"].astext


def _vp_fields(model: Any, rtype: str) -> dict[str, Any]:
    """Return the allowlisted VirtualPOS expressions used by filters and sorting."""
    r = model.raw_payload
    fields: dict[str, dict[str, Any]] = {
        "client": {
            "uuid": func.coalesce(r["uuid"].astext, model.external_id),
            "social_id": r["social_id"].astext,
            "name": func.concat_ws(" ", r["first_name"].astext, r["last_name"].astext),
            "email": r["email"].astext,
            "phone_number": r["phone_number"].astext,
            "status": r["status"].astext,
        },
        "plan": {
            "id": func.coalesce(r["id"].astext, model.external_id),
            "name": r["name"].astext,
            "amount": r["amount"].astext,
            "automatic_renewal": r["automatic_renewal"].astext,
            "is_active": r["is_active"].astext,
            "show_in_terminal": r["show_in_terminal"].astext,
        },
        "subscription": {
            "id": func.coalesce(r["id"].astext, model.external_id),
            "status": r["status"].astext,
            "social_id": r["client"]["social_id"].astext,
            "amount": r["amount"].astext,
            "suscription_date": r["suscription_date"].astext,
            "canceled_at": r["canceled_at"].astext,
        },
        "charge": {
            "id": func.coalesce(r["id"].astext, model.external_id),
            "status": r["status"].astext,
            "subscription_id": _vp_charge_subscription_field(model, r),
            "amount": r["amount"].astext,
            "charge_date": r["charge_date"].astext,
        },
        "payment": {
            "uuid": func.coalesce(r["order"]["uuid"].astext, model.external_id),
            "status": r["order"]["status"].astext,
            "social_id": r["client"]["social_id"].astext,
            "amount": r["order"]["amount"].astext,
            "authorized_at": r["order"]["authorized_at"].astext,
        },
    }
    return fields.get(rtype, {})


def _vp_numeric(expression: Any):
    value = cast(expression, String)
    return case((value.op("~")(r"^\s*-?\d+(\.\d+)?\s*$"), cast(value, Numeric)), else_=None)


def _vp_date(expression: Any):
    value = cast(expression, String)
    # VirtualPOS dates are ISO strings. Invalid or incomplete values remain last.
    return case((value.op("~")(r"^\d{4}-\d{2}-\d{2}"), cast(func.substring(value, 1, 10), Date)), else_=None)


def _vp_filter(model: Any, rtype: str, ff: str, q: str):
    """Build a JSONB search expression on raw_payload for centralized VirtualPOS records."""
    field = _vp_fields(model, rtype).get(ff)
    if field is None:
        raise HTTPException(status_code=422, detail={"code": "invalid_filter_field", "message": "Campo de filtro no válido."})
    lo = q.strip().lower()
    if ff == "status":
        return func.lower(cast(field, String)) == lo
    if ff in {"automatic_renewal", "is_active", "show_in_terminal"}:
        if lo in {"activo", "activa", "true", "t", "1", "si", "sí"}:
            return cast(field, String).ilike("%true%") | cast(field, String).ilike("%t%")
        if lo in {"inactivo", "inactiva", "false", "f", "0", "no"}:
            return cast(field, String).ilike("%false%") | cast(field, String).ilike("%f%")
        raise HTTPException(status_code=422, detail={"code": "expected_boolean_value", "message": f"El campo {ff} debe ser verdadero o falso."})
    # Escape SQL wildcards so user text is always a literal partial match.
    needle = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return cast(field, String).ilike(f"%{needle}%", escape="\\")


def _list_vp(
    source: str,
    db: Session,
    resource_type: str | None,
    filter_field: str | None,
    query: str | None,
    sort_field: str | None,
    sort_direction: Literal["asc", "desc"],
    offset: int,
    limit: int,
    filters: list[str] | None = None,
    amount_min: str | None = None,
    amount_max: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
) -> dict[str, Any]:
    if not resource_type or resource_type not in _VP_MODEL:
        return {"items": [], "total": 0, "offset": offset, "limit": limit}
    model = _VP_MODEL[resource_type]
    sources = _vp_src(source)
    requested_filters: list[tuple[str, str]] = []
    if filter_field and query:
        requested_filters.append((filter_field, query))
    for item in filters or []:
        field_name, separator, value = item.partition(":")
        if not separator or not field_name or not value.strip():
            raise HTTPException(status_code=422, detail={"code": "invalid_filter_format", "message": "Los filtros deben tener el formato campo:valor."})
        requested_filters.append((field_name, value))
    secondary_status_filters = [
        value for field_name, value in requested_filters
        if resource_type == "subscription" and field_name == "secondary_status"
    ]
    secondary_status_filter = bool(secondary_status_filters)
    secondary_status_sort = resource_type == "subscription" and sort_field == "secondary_status"
    stmt = select(model).where(model.source.in_(sources))
    cnt = select(func.count()).select_from(model).where(model.source.in_(sources))
    for field_name, value in requested_filters:
        if field_name == "secondary_status":
            if resource_type != "subscription":
                raise HTTPException(status_code=422, detail={"code": "secondary_status_filter_invalid", "message": "El filtro de estado secundario solo vale para suscripciones."})
            continue
        expr = _vp_filter(model, resource_type, field_name, value)
        stmt = stmt.where(expr)
        cnt = cnt.where(expr)
    fields = _vp_fields(model, resource_type)
    if amount_min is not None or amount_max is not None:
        amount = fields.get("amount")
        if amount is None:
            raise HTTPException(status_code=422, detail={"code": "amount_range_unsupported", "message": "Este recurso no admite filtrar por rango de monto."})
        if amount_min is not None:
            try:
                minimum = float(amount_min)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail={"code": "amount_min_not_numeric", "message": "El monto mínimo debe ser numérico."}) from exc
            expr = _vp_numeric(amount) >= minimum
            stmt = stmt.where(expr)
            cnt = cnt.where(expr)
        if amount_max is not None:
            try:
                maximum = float(amount_max)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail={"code": "amount_max_not_numeric", "message": "El monto máximo debe ser numérico."}) from exc
            expr = _vp_numeric(amount) <= maximum
            stmt = stmt.where(expr)
            cnt = cnt.where(expr)
    date_field = {
        "subscription": "suscription_date",
        "charge": "charge_date",
        "payment": "authorized_at",
    }.get(resource_type)
    if date_from is not None or date_to is not None:
        if date_field is None:
            raise HTTPException(status_code=422, detail={"code": "date_range_unsupported", "message": "Este recurso no admite filtrar por rango de fechas."})
        date_expression = _vp_date(fields[date_field])
        for value, operator, parameter_name in (
            (date_from, ">=", "date_from"),
            (date_to, "<=", "date_to"),
        ):
            if value is None:
                continue
            try:
                parsed = date.fromisoformat(value)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail={"code": "invalid_date_format", "message": f"El parámetro {parameter_name} debe tener el formato AAAA-MM-DD."}) from exc
            expr = date_expression >= parsed if operator == ">=" else date_expression <= parsed
            stmt = stmt.where(expr)
            cnt = cnt.where(expr)
    if sort_field and not secondary_status_sort:
        expression = _vp_sort_field(model, resource_type, sort_field)
        stmt = stmt.order_by(
            (expression.asc() if sort_direction == "asc" else expression.desc()).nullslast(),
            model.updated_at.desc(),
            model.external_id.asc(),
        )
    elif not secondary_status_sort:
        if resource_type == "charge":
            stmt = stmt.order_by(_vp_date(fields["charge_date"]).desc().nullslast(), model.updated_at.desc(), model.external_id.asc())
        elif resource_type == "payment":
            stmt = stmt.order_by(_vp_date(fields["authorized_at"]).desc().nullslast(), model.updated_at.desc(), model.external_id.asc())
        else:
            stmt = stmt.order_by(model.updated_at.desc(), model.external_id.asc())
    if secondary_status_filter or secondary_status_sort:
        records = db.scalars(stmt).all()
        enrichment = _sub_enrichment(db, list(records))
        if secondary_status_filter:
            for needle in secondary_status_filters:
                records = [
                    r for r in records
                    if needle.strip().lower() == (enrichment.get((r.source, r.external_id), {}).get("secondary_status") or "").lower()
                ]
        if secondary_status_sort:
            records.sort(
                key=lambda r: (enrichment.get((r.source, r.external_id), {}).get("secondary_status") or "").casefold(),
                reverse=sort_direction == "desc",
            )
        total = len(records)
        page = records[offset: offset + limit]
        items = [_cstg(r, resource_type, enrichment.get((r.source, r.external_id))) for r in page]
        return {"items": items, "total": total, "offset": offset, "limit": limit}
    records = db.scalars(stmt.offset(offset).limit(limit)).all()
    if resource_type == "subscription" and records:
        enrichment = _sub_enrichment(db, list(records))
        items = [_cstg(r, resource_type, enrichment.get((r.source, r.external_id))) for r in records]
    elif resource_type in {"plan", "charge", "payment"} and records:
        enrichment = _vp_related_extras(db, list(records), resource_type)
        items = [_cstg(r, resource_type, enrichment.get((r.source, r.external_id))) for r in records]
    else:
        items = [_cstg(r, resource_type) for r in records]
    return {
        "items": items,
        "total": db.scalar(cnt) or 0,
        "offset": offset,
        "limit": limit,
    }


def _toku_client_lookup(column: Any, model: Any) -> Any:
    """Resuelve un campo del cliente Toku desde la suscripcion o la deuda.

    Los payloads de Toku solo traen el id del cliente y `client_social_id` no se
    materializa para este canal, asi que el RUT y el nombre se buscan en `clients`.
    """
    return (
        select(column)
        .where(CClient.source == "toku", CClient.external_id == model.client_external_id)
        .correlate(model)
        .scalar_subquery()
    )


def _toku_sub_client(column: Any) -> Any:
    return _toku_client_lookup(column, CSub)


def _toku_charge_client(column: Any) -> Any:
    return _toku_client_lookup(column, CCharge)


_TOKU_SUB_CLIENT_NAME = func.trim(func.concat_ws(" ", CClient.first_name, CClient.last_name))


def _toku_sub_dates(record: Any) -> dict[str, Any]:
    """Alta y baja CONSOLIDADAS de una suscripcion Toku para la lista (L6-DASH, ficha d142).

    El payload crudo de la API no trae la baja de una suscripcion eliminada (solo el reporte de Productos la tiene,
    TK-PAR-05) y su `anchor` es el proximo cobro, no el alta. La lista ya filtra y ordena por estas columnas.
    """
    return {"start_date": record.suscription_date, "end_date": record.canceled_at}


def _toku_sub_client_data(db: Session, records: list[Any]) -> dict[str, dict]:
    """Mapea {external_id del registro: {client_rut, client_name}} en una consulta."""
    client_ids = {r.client_external_id for r in records if r.client_external_id}
    if not client_ids:
        return {}
    rows = db.execute(
        select(CClient.external_id, CClient.social_id, _TOKU_SUB_CLIENT_NAME)
        .where(CClient.source == "toku", CClient.external_id.in_(client_ids))
    ).all()
    by_client = {row[0]: {"client_rut": row[1], "client_name": row[2]} for row in rows}
    return {
        record.external_id: by_client.get(record.client_external_id, {})
        for record in records
        if record.client_external_id
    }


def _toku_filter(model: Any, rtype: str, ff: str, q: str):
    raw = model.raw_payload
    fields: dict[str, dict[str, Any]] = {
        "customer": {
            "id": model.external_id,
            "government_id": CClient.social_id,
            "name": CClient.first_name,
            "mail": CClient.email,
            "phone_number": CClient.phone_number,
        },
        "subscription": {
            "id": model.external_id,
            "customer": CSub.client_external_id,
            "client_rut": _toku_sub_client(CClient.social_id),
            "client_name": _toku_sub_client(_TOKU_SUB_CLIENT_NAME),
            "amount": CSub.amount,
            "status": CSub.status,
            "anchor": CSub.suscription_date,
            "end_date": CSub.canceled_at,
        },
        "payment_method": {
            "id": model.external_id,
            "status": CPaymentMethod.status,
            "created_at": func.coalesce(raw["created_at"].astext, raw["payment_method"]["created_at"].astext),
            "bank_name": func.coalesce(raw["bank_name"].astext, raw["payment_method"]["card"]["bank_name"].astext),
            "card_brand": func.coalesce(raw["card_brand"].astext, raw["payment_method"]["card"]["card_brand"].astext),
            "last_digits": func.coalesce(raw["last_digits"].astext, raw["payment_method"]["card"]["last_digits"].astext),
            "card_type": func.coalesce(raw["card_type"].astext, raw["payment_method"]["card"]["card_type"].astext),
            "customer_id": CPaymentMethod.client_external_id,
        },
        "invoice": {
            "id": model.external_id,
            "customer": CCharge.client_external_id,
            "subscription": CCharge.subscription_external_id,
            "client_rut": _toku_charge_client(CClient.social_id),
            "client_name": _toku_charge_client(_TOKU_SUB_CLIENT_NAME),
            "amount": CCharge.amount,
            "is_paid": raw["is_paid"].astext,
            "status": CCharge.status,
            "due_date": CCharge.charge_date,
        },
        "transaction": {
            "id": model.external_id,
            "customer_id": CPayment.client_external_id,
            "client_rut": raw["customer"]["government_id"].astext,
            "client_name": raw["customer"]["name"].astext,
            "subscription_id": func.coalesce(raw["subscription_id"].astext, raw["transaction"]["subscription_id"].astext),
            "amount": CPayment.amount,
            "transaction_date": CPayment.payment_date,
        },
    }
    field = fields.get(rtype, {}).get(ff)
    if field is None:
        raise HTTPException(status_code=422, detail={"code": "invalid_filter_field", "message": "Campo de filtro no válido."})
    return cast(field, String).ilike(f"%{q.strip()}%")


def _toku_sort_field(model: Any, rtype: str, field_name: str):
    raw = model.raw_payload
    fields = {
        "customer": {"id": model.external_id, "government_id": CClient.social_id, "name": CClient.first_name, "mail": CClient.email, "phone_number": CClient.phone_number},
        "subscription": {"id": model.external_id, "customer": CSub.client_external_id, "client_rut": _toku_sub_client(CClient.social_id), "client_name": _toku_sub_client(_TOKU_SUB_CLIENT_NAME), "amount": CSub.amount, "status": CSub.status, "anchor": CSub.suscription_date, "end_date": CSub.canceled_at},
        "payment_method": {"id": model.external_id, "status": CPaymentMethod.status, "created_at": func.coalesce(raw["created_at"].astext, raw["payment_method"]["created_at"].astext), "bank_name": func.coalesce(raw["bank_name"].astext, raw["payment_method"]["card"]["bank_name"].astext), "card_brand": func.coalesce(raw["card_brand"].astext, raw["payment_method"]["card"]["card_brand"].astext), "last_digits": func.coalesce(raw["last_digits"].astext, raw["payment_method"]["card"]["last_digits"].astext), "card_type": func.coalesce(raw["card_type"].astext, raw["payment_method"]["card"]["card_type"].astext), "customer_id": CPaymentMethod.client_external_id},
        "invoice": {"id": model.external_id, "customer": CCharge.client_external_id, "subscription": CCharge.subscription_external_id, "client_rut": _toku_charge_client(CClient.social_id), "client_name": _toku_charge_client(_TOKU_SUB_CLIENT_NAME), "amount": CCharge.amount, "is_paid": raw["is_paid"].astext, "status": CCharge.status, "due_date": CCharge.charge_date},
        "transaction": {"id": model.external_id, "customer_id": CPayment.client_external_id, "client_rut": raw["customer"]["government_id"].astext, "client_name": raw["customer"]["name"].astext, "subscription_id": func.coalesce(raw["subscription_id"].astext, raw["transaction"]["subscription_id"].astext), "amount": CPayment.amount, "transaction_date": CPayment.payment_date},
    }
    field = fields.get(rtype, {}).get(field_name)
    if field is None:
        raise HTTPException(status_code=422, detail={"code": "invalid_sort_field", "message": "Campo de orden no válido."})
    return field


def _vp_sort_field(model: Any, rtype: str, field_name: str):
    field = _vp_fields(model, rtype).get(field_name)
    if field is None:
        raise HTTPException(status_code=422, detail={"code": "invalid_sort_field", "message": "Campo de orden no válido."})
    if field_name == "amount":
        return _vp_numeric(field)
    if field_name in {"suscription_date", "canceled_at", "charge_date", "authorized_at"}:
        return _vp_date(field)
    return func.lower(cast(field, String))


def _list_toku(
    db: Session,
    resource_type: str | None,
    filter_field: str | None,
    query: str | None,
    sort_field: str | None,
    sort_direction: Literal["asc", "desc"],
    offset: int,
    limit: int,
) -> dict[str, Any]:
    if not resource_type or resource_type not in _TOKU_MODEL:
        return {"items": [], "total": 0, "offset": offset, "limit": limit}
    model = _TOKU_MODEL[resource_type]
    statement = select(model).where(model.source == "toku")
    count_statement = select(func.count()).select_from(model).where(model.source == "toku")
    secondary_status_filter = resource_type == "subscription" and filter_field == "secondary_status"
    secondary_status_sort = resource_type == "subscription" and sort_field == "secondary_status"
    if filter_field and query and not secondary_status_filter:
        expression = _toku_filter(model, resource_type, filter_field, query)
        statement = statement.where(expression)
        count_statement = count_statement.where(expression)
    if sort_field and not secondary_status_sort:
        expression = _toku_sort_field(model, resource_type, sort_field)
        statement = statement.order_by((expression.asc() if sort_direction == "asc" else expression.desc()).nullslast(), model.updated_at.desc())
    elif not secondary_status_sort:
        date_fields = {
        "subscription": CSub.suscription_date,
        "invoice": CCharge.charge_date,
        "transaction": CPayment.payment_date,
    }
        date_field = date_fields.get(resource_type)
        if date_field is not None:
            statement = statement.order_by(date_field.desc().nullslast(), model.updated_at.desc())
        elif resource_type == "payment_method":
            created_at = func.coalesce(model.raw_payload["created_at"].astext, model.raw_payload["payment_method"]["created_at"].astext)
            statement = statement.order_by(created_at.desc().nullslast(), model.updated_at.desc())
        else:
            statement = statement.order_by(model.updated_at.desc())
    if secondary_status_filter or secondary_status_sort:
        records = db.scalars(statement).all()
        enrichment = _sub_enrichment(db, list(records))
        if secondary_status_filter:
            needle = query.strip().lower() if query else ""
            records = [
                record for record in records
                if needle == (enrichment.get((record.source, record.external_id), {}).get("secondary_status") or "").lower()
            ]
        if secondary_status_sort:
            records.sort(
                key=lambda record: (
                    enrichment.get((record.source, record.external_id), {}).get("secondary_status") or ""
                ).casefold(),
                reverse=sort_direction == "desc",
            )
        total = len(records)
        records = records[offset : offset + limit]
        client_data = _toku_sub_client_data(db, list(records))
        items = [
            _cstg(
                record,
                resource_type,
                {
                    **(enrichment.get((record.source, record.external_id)) or {}),
                    **client_data.get(record.external_id, {}),
                    **_toku_sub_dates(record),
                },
            )
            for record in records
        ]
        return {"items": items, "total": total, "offset": offset, "limit": limit}
    records = db.scalars(statement.offset(offset).limit(limit)).all()
    if resource_type == "subscription" and records:
        enrichment = _sub_enrichment(db, list(records))
        client_data = _toku_sub_client_data(db, list(records))
        items = [
            _cstg(
                r,
                resource_type,
                {**(enrichment.get((r.source, r.external_id)) or {}), **client_data.get(r.external_id, {}), **_toku_sub_dates(r)},
            )
            for r in records
        ]
    elif resource_type == "invoice" and records:
        client_data = _toku_sub_client_data(db, list(records))
        items = [_cstg(r, resource_type, client_data.get(r.external_id)) for r in records]
    else:
        items = [_cstg(record, resource_type) for record in records]
    return {
        "items": items,
        "total": db.scalar(count_statement) or 0,
        "offset": offset,
        "limit": limit,
    }


def _payku_filter(model: Any, rtype: str, ff: str, q: str):
    raw = model.raw_payload
    fields: dict[str, dict[str, Any]] = {
        "client": {
            "id": model.external_id,
            "rut": CClient.social_id,
            "name": func.coalesce(func.nullif(func.concat_ws(" ", CClient.first_name, CClient.last_name), ""), raw["name"].astext),
            "email": CClient.email,
            "phone": CClient.phone_number,
        },
        "plan": {"id": model.external_id, "status": CPlan.status, "name": CPlan.name},
        "subscription": {
            "id": model.external_id,
            "status": CSub.status,
            "rut": CSub.client_social_id,
            "start": CSub.suscription_date,
            "end": CSub.canceled_at,
        },
        "transaction": {
            "id": model.external_id,
            "status": CPayment.status,
            "subscriptions": func.coalesce(raw["subscriptions"].astext, raw["transaction"]["subscriptions"].astext),
            "amount": CPayment.amount,
            "created_at": CPayment.payment_date,
        },
    }
    field = fields.get(rtype, {}).get(ff)
    if field is None:
        raise HTTPException(status_code=422, detail={"code": "invalid_filter_field", "message": "Campo de filtro no válido."})
    return cast(field, String).ilike(f"%{q.strip()}%")


def _payku_sort_field(model: Any, rtype: str, field_name: str):
    raw = model.raw_payload
    fields = {
        "client": {"id": model.external_id, "rut": CClient.social_id, "name": func.coalesce(func.nullif(func.concat_ws(" ", CClient.first_name, CClient.last_name), ""), raw["name"].astext), "email": CClient.email, "phone": CClient.phone_number},
        "plan": {"id": model.external_id, "status": CPlan.status, "name": CPlan.name},
        "subscription": {"id": model.external_id, "status": CSub.status, "rut": CSub.client_social_id, "start": CSub.suscription_date, "end": CSub.canceled_at},
        "transaction": {"id": model.external_id, "status": CPayment.status, "subscriptions": func.coalesce(raw["subscriptions"].astext, raw["transaction"]["subscriptions"].astext), "amount": CPayment.amount, "created_at": CPayment.payment_date},
    }
    field = fields.get(rtype, {}).get(field_name)
    if field is None:
        raise HTTPException(status_code=422, detail={"code": "invalid_sort_field", "message": "Campo de orden no válido."})
    return field


def _payku_plan_counts(db: Session, records: list[Any]) -> dict[str, dict]:
    """Mapea {external_id del plan: {active_subscriptions, collectible_subscriptions}}.

    `active_subscriptions` cuenta por el estado de la suscripcion; `collectible_subscriptions`
    aplica el mismo criterio de estado secundario `cobrable` que `_sub_enrichment`.
    """
    plan_ids = {r.external_id for r in records if r.external_id}
    if not plan_ids:
        return {}
    subscriptions = db.execute(
        select(CSub.external_id, CSub.plan_external_id, CSub.status)
        .where(CSub.source == "payku", CSub.plan_external_id.in_(plan_ids))
    ).all()
    if not subscriptions:
        return {plan_id: {"active_subscriptions": 0, "collectible_subscriptions": 0} for plan_id in plan_ids}
    rows = db.execute(
        select(PkTx.subscription_id, func.max(PkTx.created_at_api).label("last_date"))
        .where(
            PkTx.subscription_id.in_({sub.external_id for sub in subscriptions}),
            func.lower(PkTx.status) == "success",
            not_excluded(PkTx.subscription_id),  # d207
        )
        .group_by(PkTx.subscription_id)
    ).all()
    last_paid_map = {row.subscription_id: row.last_date for row in rows if row.last_date}
    counts = {plan_id: {"active_subscriptions": 0, "collectible_subscriptions": 0} for plan_id in plan_ids}
    for sub in subscriptions:
        bucket = counts.get(sub.plan_external_id)
        if bucket is None or str(sub.status or "").lower() not in _ACTIVE_STATUSES:
            continue
        bucket["active_subscriptions"] += 1
        if _secondary_status(sub.status or "", last_paid_map.get(sub.external_id)) == "cobrable":
            bucket["collectible_subscriptions"] += 1
    return counts


def _list_payku(
    db: Session,
    resource_type: str | None,
    filter_field: str | None,
    query: str | None,
    sort_field: str | None,
    sort_direction: Literal["asc", "desc"],
    offset: int,
    limit: int,
) -> dict[str, Any]:
    if not resource_type or resource_type not in _PAYKU_MODEL:
        return {"items": [], "total": 0, "offset": offset, "limit": limit}
    model = _PAYKU_MODEL[resource_type]
    statement = select(model).where(model.source == "payku")
    count_statement = select(func.count()).select_from(model).where(model.source == "payku")
    if filter_field and query:
        expression = _payku_filter(model, resource_type, filter_field, query)
        statement = statement.where(expression)
        count_statement = count_statement.where(expression)
    if sort_field:
        expression = _payku_sort_field(model, resource_type, sort_field)
        statement = statement.order_by((expression.asc() if sort_direction == "asc" else expression.desc()).nullslast(), model.updated_at.desc())
    else:
        date_field = {"subscription": CSub.suscription_date, "transaction": CPayment.payment_date}.get(resource_type)
        if date_field is not None:
            statement = statement.order_by(date_field.desc().nullslast(), model.updated_at.desc())
        else:
            statement = statement.order_by(model.updated_at.desc())
    records = db.scalars(statement.offset(offset).limit(limit)).all()
    if resource_type == "subscription" and records:
        enrichment = _sub_enrichment(db, list(records), "payku")
        items = [_cstg(r, resource_type, enrichment.get((r.source, r.external_id))) for r in records]
    elif resource_type == "plan" and records:
        plan_counts = _payku_plan_counts(db, list(records))
        items = [_cstg(r, resource_type, plan_counts.get(r.external_id)) for r in records]
    else:
        items = [_cstg(record, resource_type) for record in records]
    return {
        "items": items,
        "total": db.scalar(count_statement) or 0,
        "offset": offset,
        "limit": limit,
    }


def _vp_centralized_dashboard(source: str, db: Session) -> dict[str, Any]:
    """Build channel dashboard from centralized CRM tables for VirtualPOS."""
    sources = _vp_src(source)

    paid_statuses = ("pagado", "aceptado", "accepted", "paid")
    metric_filters = {
        "client": (func.lower(CClient.status) == "activo",),
        "plan": (func.lower(CPlan.is_active).in_(("true", "t", "1")),),
        "subscription": (func.lower(CSub.status) == "activa",),
        "charge": (func.lower(CCharge.status).in_(paid_statuses),),
        "payment": (func.lower(CPayment.status).in_(paid_statuses),),
    }


    resource_counts = {
        rtype: db.scalar(
            select(func.count()).select_from(model).where(model.source.in_(sources), *metric_filters[rtype])
        ) or 0
        for rtype, model in _VP_MODEL.items()
    }

    # Status distribution using centralized status columns
    statuses: list[dict[str, Any]] = []
    for rtype, model in _VP_MODEL.items():
        rows = db.execute(
            select(model.status, func.count().label("n"))
            .where(model.source.in_(sources), model.status.isnot(None))
            .group_by(model.status)
        ).all()
        for row in rows:
            statuses.append({"resource": rtype, "status": str(row[0]), "count": row[1]})

    # Resource amounts from centralized amount columns
    resource_amounts: dict[str, float] = {}
    for rtype, model in _VP_MODEL.items():
        if hasattr(model, "amount"):
            rows = db.execute(
                select(model.amount).where(
                    model.source.in_(sources), model.amount.isnot(None), *metric_filters[rtype]
                )
            ).scalars().all()
            total_amount = sum(_amount(v) for v in rows)
            if total_amount:
                resource_amounts[rtype] = round(total_amount, 2)

    # Cobrable subscriptions: active + paid within the last 6 months
    # Query 1: last paid charge per sub (all paid charges, no active filter needed)
    six_months_ago_str = str(datetime.now(tz=timezone.utc).date() - timedelta(days=182))
    collectible_last_paid = db.execute(
        select(CCharge.subscription_external_id, func.max(CCharge.charge_date).label("last_date"))
        .where(
            CCharge.source.in_(sources),
            CCharge.subscription_external_id.isnot(None),
            func.lower(CCharge.status).in_(tuple(_PAID_STATUSES_GEN)),
        )
        .group_by(CCharge.subscription_external_id)
    ).all()
    recently_paid_ids = {sub_id for sub_id, last_date in collectible_last_paid if last_date and last_date >= six_months_ago_str}
    # Query 2: active sub IDs + amounts (reused by alerts, no extra query there)
    active_sub_rows_for_collectible = db.execute(
        select(CSub.external_id, CSub.amount)
        .where(CSub.source.in_(sources), func.lower(CSub.status).in_(tuple(_ACTIVE_STATUSES)))
    ).all()
    active_sub_ids_for_alerts = {sub_id for sub_id, _ in active_sub_rows_for_collectible}
    collectible_list = [(sub_id, amt) for sub_id, amt in active_sub_rows_for_collectible if sub_id in recently_paid_ids]
    resource_counts["subscription_cobrable"] = len(collectible_list)
    resource_amounts["subscription_cobrable"] = round(sum(_amount(amt) for _, amt in collectible_list), 2)

    # Activity: charges grouped by month using centralized charge_date
    activity_by_month: dict[tuple[int, int], dict[str, float]] = defaultdict(lambda: {"count": 0, "amount": 0})
    charge_rows = db.execute(
        select(CCharge.charge_date, CCharge.amount).where(CCharge.source.in_(sources))
    ).all()
    for charge_date, amount in charge_rows:
        month = _month(charge_date)
        if month:
            activity_by_month[month]["count"] += 1
            activity_by_month[month]["amount"] += _amount(amount)
    activity = [
        {"year": yr, "month": mo, "count": int(v["count"]), "amount": round(v["amount"], 2)}
        for (yr, mo), v in sorted(activity_by_month.items())
    ]

    # Extended data: load subscriptions (small set ~8k) for KPIs and monthly charts
    subs = db.scalars(select(CSub).where(CSub.source.in_(sources))).all()
    payments_rows = db.execute(
        select(CPayment.payment_date, CPayment.amount, CPayment.status).where(CPayment.source.in_(sources))
    ).all()
    charges_rows = db.execute(
        select(CCharge.charge_date, CCharge.amount, CCharge.status).where(CCharge.source.in_(sources))
    ).all()

    sub_paid_periods = db.execute(
        select(
            CCharge.subscription_external_id,
            func.substring(CCharge.charge_date, 1, 7).label("period"),
        )
        .where(
            CCharge.source.in_(sources),
            CCharge.subscription_external_id.isnot(None),
            func.lower(CCharge.status).in_(tuple(_PAID_STATUSES_GEN)),
        )
        .distinct()
    ).all()
    sub_paid_by_month: defaultdict[tuple[int, int], set[str]] = defaultdict(set)
    for _sub_id, _period in sub_paid_periods:
        _m = _month(_period)
        if _m:
            sub_paid_by_month[_m].add(_sub_id)

    # Build adapter objects for _vp_extended_data reuse
    class _Rec:
        __slots__ = ("payload", "resource_type")
        def __init__(self, rt: str, p: dict):
            self.resource_type = rt
            self.payload = p

    vp_records: list[Any] = []
    current_amounts = load_current_amount(db, family="crm", sources=sources)
    for s in subs:
        raw = dict(s.raw_payload or {})
        current_amount = current_amounts.get((s.source, s.external_id))
        if current_amount is not None:
            raw["monto_vigente"] = float(current_amount)
        vp_records.append(_Rec("subscription", raw))
    for cd, amt, st in charges_rows:
        vp_records.append(_Rec("charge", {"charge_date": cd, "amount": amt, "status": st}))
    for pd, amt, st in payments_rows:
        vp_records.append(_Rec("payment", {"order": {"authorized_at": pd, "amount": amt, "status": st}}))

    extended = _vp_extended_data(vp_records)  # type: ignore[arg-type]

    def _month_window(yr: int, mo: int, n: int = 6) -> list[tuple[int, int]]:
        base = yr * 12 + mo - 1
        return [((base - i) // 12, (base - i) % 12 + 1) for i in range(n)]

    all_c_months = sorted(
        {(e["year"], e["month"]) for e in extended.get("active_subs_monthly", [])}
        | set(sub_paid_by_month.keys())
    )
    extended["cobrable_subs_monthly"] = [
        {
            "year": yr,
            "month": mo,
            "count": len(set().union(*(sub_paid_by_month.get(m, set()) for m in _month_window(yr, mo)))),
        }
        for yr, mo in all_c_months
    ]

    centralized_alerts = _vp_centralized_alerts(db, list(sources), paid_statuses, active_sub_ids_for_alerts, recently_paid_ids)
    extended["alerts"] = extended.get("alerts", []) + centralized_alerts
    latest_run = db.scalars(
        select(SyncRun)
        .where(SyncRun.source.in_(sources))
        .order_by(SyncRun.started_at.desc())
        .limit(1)
    ).first()

    # Churn rate por fuente (virtualpos1 / virtualpos2) para el filtro del gráfico
    extended["churn_rate_monthly_vp1"] = _compute_churn_rate_series([s for s in subs if s.source == "virtualpos1"])
    extended["churn_rate_monthly_vp2"] = _compute_churn_rate_series([s for s in subs if s.source == "virtualpos2"])

    # Cobros rechazados por motivo: query directa con raw_payload solo para rechazados
    _rej_sts = {"rechazado", "rejected", "failed", "failure", "declined", "error"}
    _card_terms_vp = ("tarjeta", "card", "cuenta bloqueada", "account blocked", "bloquead", "vencid", "expired")
    rej_charge_rows = db.execute(
        select(CCharge.charge_date, CCharge.amount, CCharge.raw_payload)
        .where(CCharge.source.in_(sources), func.lower(CCharge.status).in_(tuple(_rej_sts)))
    ).all()
    rej_by_month: dict[tuple[int, int], dict[str, dict[str, float]]] = defaultdict(
        lambda: defaultdict(lambda: {"count": 0.0, "amount": 0.0})
    )
    for _cd, _amt, _rp in rej_charge_rows:
        _m = _month(_cd)
        if not _m:
            continue
        _rp_d = _rp if isinstance(_rp, dict) else {}
        _rej_obj = _rp_d.get("rejected_object") if isinstance(_rp_d.get("rejected_object"), dict) else {}
        _code = str(_rej_obj.get("code") or "")
        _reason = str(_rej_obj.get("message") or _rp_d.get("razon_rechazo") or _rp_d.get("reason") or _rp_d.get("rejection_reason") or "")
        _combined = f"{_code} {_reason}".lower()
        _bucket = "Cambio de tarjeta" if any(t in _combined for t in _card_terms_vp) else "Reintento"
        rej_by_month[_m][_bucket]["count"] += 1
        rej_by_month[_m][_bucket]["amount"] += _amount(_amt)
    extended["rejected_charges_monthly"] = [
        {"year": yr, "month": mo, "status": st, "count": int(v["count"]), "amount": round(v["amount"], 2)}
        for (yr, mo), bkts in sorted(rej_by_month.items())
        for st, v in sorted(bkts.items())
    ]
    # UI-29: definicion unica (charge_stats), sin cargos con fecha posterior a hoy.
    extended["kpis"]["rejected_charges"] = rejected_month_kpi(
        ({"date": _cd, "status": "rechazado", "amount": _amt} for _cd, _amt, _rp in rej_charge_rows),
        rejected_month.now_chile().date(),
        "virtualpos",
    )

    return {
        "source": source,
        "records": sum(resource_counts.values()),
        "resources": resource_counts,
        "resource_amounts": resource_amounts,
        "statuses": statuses,
        "activity_resource": "charge",
        "activity": activity,
        "years": sorted({e["year"] for e in activity}, reverse=True),
        "last_sync": (
            {
                "status": latest_run.status,
                "started_at": latest_run.started_at,
                "finished_at": latest_run.finished_at,
                "records_processed": latest_run.records_processed,
            }
            if latest_run
            else None
        ),
        **extended,
    }


def _month_coverage_gaps(entries: list[dict[str, Any]]) -> list[dict[str, int]]:
    """Meses sin transacciones entre el primer y el ultimo mes con datos (cruza anios)."""
    present = {(int(e["year"]), int(e["month"])) for e in entries if e.get("year") and e.get("month")}
    if len(present) < 2:
        return []
    first, last = min(present), max(present)
    gaps: list[dict[str, int]] = []
    year, month = first
    while (year, month) < last:
        month += 1
        if month > 12:
            year, month = year + 1, 1
        if (year, month) < last and (year, month) not in present:
            gaps.append({"year": year, "month": month})
    return gaps


def _payment_rejected_month_kpi(db: Session, source: str) -> dict[str, Any]:
    """`rejected_charges` de Toku/Payku: transacciones rechazadas del mes hasta hoy (UI-29, charge_stats)."""
    today = rejected_month.now_chile().date()
    month_start = today.replace(day=1).isoformat()
    day = func.substring(CPayment.payment_date, 1, 10)
    rows = db.execute(
        select(day, CPayment.status, func.count(), func.coalesce(func.sum(
            case((CPayment.amount.op("~")(r"^\d+(\.\d+)?$"), cast(CPayment.amount, Numeric)), else_=0)
        ), 0))
        .where(CPayment.source == source, day >= month_start, day <= today.isoformat())
        .group_by(day, CPayment.status)
    ).all()
    return rejected_month_kpi(
        ({"date": d, "status": st, "count": n, "amount": float(amt)} for d, st, n, amt in rows), today, source
    )


def _toku_centralized_dashboard(db: Session) -> dict[str, Any]:
    # TK-13: MRR, ARPU y activas sobre «suscripcion activa efectiva» (DEC-18; app/services/toku_active.py).
    effective = EffectiveActive(db)
    all_toku_subscriptions = list(db.scalars(select(CSub).where(CSub.source == "toku")))
    active_subscriptions = effective.filter(all_toku_subscriptions)
    active_ids = {subscription.external_id for subscription in active_subscriptions}
    resource_counts = {
        rtype: db.scalar(select(func.count()).select_from(model).where(model.source == "toku")) or 0
        for rtype, model in _TOKU_MODEL.items()
    }
    resource_counts["subscription"] = len(active_subscriptions)
    resource_counts["payment_method"] = db.scalar(
        select(func.count()).select_from(CPaymentMethod).where(
            CPaymentMethod.source == "toku", func.lower(CPaymentMethod.status) == "chargeable"
        )
    ) or 0
    resource_counts["invoice"] = db.scalar(
        select(func.count()).select_from(CCharge).where(
            CCharge.source == "toku", func.upper(CCharge.status) == "PAID"
        )
    ) or 0
    resource_counts["transaction"] = db.scalar(
        select(func.count()).select_from(CPayment).where(
            CPayment.source == "toku", func.upper(CPayment.status) == "SUCCESS"
        )
    ) or 0
    statuses: list[dict[str, Any]] = []
    for rtype, model in _TOKU_MODEL.items():
        rows = db.execute(
            select(model.status, func.count())
            .where(model.source == "toku", model.status.isnot(None))
            .group_by(model.status)
        ).all()
        statuses.extend({"resource": rtype, "status": str(status), "count": count} for status, count in rows)

    resource_amounts: dict[str, float] = {}
    for rtype, model in _TOKU_MODEL.items():
        if hasattr(model, "amount"):
            values = db.scalars(select(model.amount).where(model.source == "toku")).all()
            total = sum(_amount(value) for value in values)
            if total:
                resource_amounts[rtype] = round(total, 2)
    resource_amounts["subscription"] = round(sum(_amount(subscription.amount) for subscription in active_subscriptions), 2)
    resource_amounts["invoice"] = round(sum(
        _amount(amount)
        for amount in db.scalars(
            select(CCharge.amount).where(CCharge.source == "toku", func.upper(CCharge.status) == "PAID")
        )
    ), 2)
    resource_amounts["transaction"] = round(sum(
        _amount(amount)
        for amount in db.scalars(
            select(CPayment.amount).where(CPayment.source == "toku", func.upper(CPayment.status) == "SUCCESS")
        )
    ), 2)

    # 'activity' = tendencia de cobros (transacciones reales, CPayment); la serie de
    # facturas (deuda emitida) se conserva sin cambios bajo 'invoice_activity'.
    def _monthly_activity(rows: Any) -> list[dict[str, Any]]:
        by_month: dict[tuple[int, int], dict[str, float]] = defaultdict(lambda: {"count": 0, "amount": 0})
        for row_date, amount in rows:
            month = _month(row_date)
            if month:
                by_month[month]["count"] += 1
                by_month[month]["amount"] += _amount(amount)
        return [
            {"year": year, "month": month, "count": int(values["count"]), "amount": round(values["amount"], 2)}
            for (year, month), values in sorted(by_month.items())
        ]

    invoice_activity = _monthly_activity(
        db.execute(select(CCharge.charge_date, CCharge.amount).where(CCharge.source == "toku"))
    )
    activity = _monthly_activity(
        db.execute(select(CPayment.payment_date, CPayment.amount).where(CPayment.source == "toku"))
    )

    class _Record:
        __slots__ = ("payload", "resource_type")

        def __init__(self, resource_type: str, payload: dict[str, Any]):
            self.resource_type = resource_type
            self.payload = payload

    records: list[Any] = []
    for subscription in all_toku_subscriptions:
        # Mismo criterio que el MRR: una suscripcion 'active' que no es activa efectiva
        # no cuenta ni como activa ni en el denominador del churn.
        if (
            str(subscription.status or "").lower() == "active"
            and subscription.external_id not in active_ids
        ):
            continue
        records.append(_Record("subscription", {
            **(subscription.raw_payload or {}), "customer": subscription.client_external_id,
            "amount": subscription.amount, "status": subscription.status,
            "anchor": subscription.suscription_date, "end_date": subscription.canceled_at,
        }))
    for invoice in db.scalars(select(CCharge).where(CCharge.source == "toku")):
        records.append(_Record("invoice", {
            **(invoice.raw_payload or {}), "amount": invoice.amount, "status": invoice.status,
            "due_date": invoice.charge_date,
        }))
    for transaction in db.scalars(select(CPayment).where(CPayment.source == "toku")):
        records.append(_Record("transaction", {
            **(transaction.raw_payload or {}), "amount": transaction.amount, "status": transaction.status,
            "transaction_date": transaction.payment_date,
        }))
    latest_run = db.scalars(
        select(SyncRun).where(SyncRun.source == "toku").order_by(SyncRun.started_at.desc()).limit(1)
    ).first()
    extended = _toku_extended_data(records)
    active_customers = {
        subscription.client_external_id
        for subscription in active_subscriptions
        if subscription.client_external_id
    }
    mrr = round(sum(_amount(subscription.amount) for subscription in active_subscriptions), 0)
    active_clients = len(active_customers) or len(active_subscriptions)
    extended["kpis"].update({
        "mrr": mrr,
        "active_subscribers": len(active_subscriptions),
        "active_clients": active_clients,
        "arpu": round(mrr / active_clients, 0) if active_clients else None,
        "rejected_charges": _payment_rejected_month_kpi(db, "toku"),
    })
    return {
        "source": "toku",
        "records": sum(resource_counts.values()),
        "resources": resource_counts,
        "resource_amounts": resource_amounts,
        "statuses": sorted(statuses, key=lambda item: (item["resource"], item["status"])),
        "activity_resource": "transaction",
        "activity": activity,
        "invoice_activity": invoice_activity,
        "years": sorted({entry["year"] for entry in activity + invoice_activity}, reverse=True),
        "last_sync": (
            {
                "status": latest_run.status,
                "started_at": latest_run.started_at,
                "finished_at": latest_run.finished_at,
                "records_processed": latest_run.records_processed,
            }
            if latest_run else None
        ),
        **extended,
    }


def _payku_centralized_dashboard(db: Session) -> dict[str, Any]:
    active_subscriptions = db.scalars(
        select(CSub).where(CSub.source == "payku", func.lower(CSub.status) == "active")
    ).all()
    successful_transactions = db.execute(
        select(CPayment.amount).where(CPayment.source == "payku", func.lower(CPayment.status) == "success")
    ).all()
    resource_counts = {
        rtype: db.scalar(select(func.count()).select_from(model).where(model.source == "payku")) or 0
        for rtype, model in _PAYKU_MODEL.items()
    }
    resource_counts["subscription"] = len(active_subscriptions)
    resource_counts["transaction"] = len(successful_transactions)
    statuses: list[dict[str, Any]] = []
    for rtype, model in _PAYKU_MODEL.items():
        rows = db.execute(
            select(model.status, func.count())
            .where(model.source == "payku", model.status.isnot(None))
            .group_by(model.status)
        ).all()
        statuses.extend({"resource": rtype, "status": str(status), "count": count} for status, count in rows)

    resource_amounts: dict[str, float] = {}
    for rtype, model in _PAYKU_MODEL.items():
        if hasattr(model, "amount"):
            total = sum(_amount(value) for value in db.scalars(select(model.amount).where(model.source == "payku")).all())
            if total:
                resource_amounts[rtype] = round(total, 2)
    resource_amounts["subscription"] = round(sum(_amount(subscription.amount) for subscription in active_subscriptions), 2)
    resource_amounts["transaction"] = round(sum(_amount(amount) for amount, in successful_transactions), 2)

    activity_by_month: dict[tuple[int, int], dict[str, float]] = defaultdict(lambda: {"count": 0, "amount": 0})
    for created_at, amount in db.execute(
        select(CPayment.payment_date, CPayment.amount).where(CPayment.source == "payku")
    ).all():
        month = _month(created_at)
        if month:
            activity_by_month[month]["count"] += 1
            activity_by_month[month]["amount"] += _amount(amount)
    activity = [
        {"year": year, "month": month, "count": int(values["count"]), "amount": round(values["amount"], 2)}
        for (year, month), values in sorted(activity_by_month.items())
    ]

    class _Record:
        __slots__ = ("payload", "resource_type")

        def __init__(self, resource_type: str, payload: dict[str, Any]):
            self.resource_type = resource_type
            self.payload = payload

    records: list[Any] = []
    for subscription in db.scalars(select(CSub).where(CSub.source == "payku")):
        records.append(_Record("subscription", {
            **(subscription.raw_payload or {}), "status": subscription.status,
            "start": subscription.suscription_date, "end": subscription.canceled_at,
            "amount": subscription.amount, "id": subscription.external_id,
            "client": {"rut": subscription.client_social_id},
        }))
    for transaction in db.scalars(select(CPayment).where(CPayment.source == "payku")):
        records.append(_Record("transaction", {
            **(transaction.raw_payload or {}), "status": transaction.status,
            "amount": transaction.amount, "created_at": transaction.payment_date,
        }))
    latest_run = db.scalars(
        select(SyncRun).where(SyncRun.source == "payku").order_by(SyncRun.started_at.desc()).limit(1)
    ).first()
    sub_tx_rows = [
        {"subscription_id": sid, "status": st, "amount": amt, "created_at": ca, "external_id": eid}
        for sid, st, amt, ca, eid in db.execute(
            select(PkTx.subscription_id, PkTx.status, PkTx.amount, PkTx.created_at_api, PkTx.external_id)
            .where(PkTx.subscription_id.isnot(None), func.lower(PkTx.status) == "success",
                   not_excluded(PkTx.subscription_id))  # d207
            .order_by(PkTx.subscription_id, PkTx.created_at_api.asc().nulls_first(), PkTx.external_id)
        ).all()
    ]
    extended = _payku_extended_data(records, sub_tx_rows)
    extended["kpis"]["rejected_charges"] = _payment_rejected_month_kpi(db, "payku")
    dated_series = (
        activity
        + extended.get("transactions_monthly", [])
        + extended.get("activation_monthly", [])
        + extended.get("churn_monthly", [])
        + extended.get("active_subs_monthly", [])
    )
    return {
        "source": "payku",
        "records": sum(resource_counts.values()),
        "resources": resource_counts,
        "resource_amounts": resource_amounts,
        "statuses": sorted(statuses, key=lambda item: (item["resource"], item["status"])),
        "activity_resource": "transaction",
        "activity": activity,
        "coverage_gaps": _month_coverage_gaps(activity),
        "years": sorted({entry["year"] for entry in dated_series}, reverse=True),
        "last_sync": (
            {
                "status": latest_run.status,
                "started_at": latest_run.started_at,
                "finished_at": latest_run.finished_at,
                "records_processed": latest_run.records_processed,
            }
            if latest_run else None
        ),
        **extended,
    }


@router.get("/records", tags=["Staging"])
def list_records(
    source: str,
    db: Session = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
    resource_type: str | None = None,
    filter_field: str | None = None,
    query: str | None = None,
    sort_field: str | None = None,
    sort_direction: Literal["asc", "desc"] = "asc",
    offset: PaginationOffset = 0,
    limit: PaginationLimit = 50,
    filters: Annotated[list[str] | None, Query()] = None,
    amount_min: str | None = None,
    amount_max: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
) -> dict[str, Any]:
    _require_source_access(current_user, source, resource_type)
    if source.startswith("virtualpos"):
        return _list_vp(
            source, db, resource_type, filter_field, query, sort_field, sort_direction, offset, limit,
            filters, amount_min, amount_max, date_from, date_to,
        )
    if source == "toku":
        return _list_toku(db, resource_type, filter_field, query, sort_field, sort_direction, offset, limit)
    if source == "payku":
        return _list_payku(db, resource_type, filter_field, query, sort_field, sort_direction, offset, limit)
    statement = select(SourceRecord).where(SourceRecord.source == source)
    count_statement = select(func.count()).select_from(SourceRecord).where(SourceRecord.source == source)
    if resource_type:
        statement = statement.where(SourceRecord.resource_type == resource_type)
        count_statement = count_statement.where(SourceRecord.resource_type == resource_type)
    if filter_field and query and resource_type:
        filter_expression = _staging_filter(source, resource_type, filter_field, query)
        statement = statement.where(filter_expression)
        count_statement = count_statement.where(filter_expression)
    records = db.scalars(statement.order_by(*_record_order(source, resource_type or "")).offset(offset).limit(limit)).all()
    return {
        "items": [_serialize(record) for record in records],
        "total": db.scalar(count_statement) or 0,
        "offset": offset,
        "limit": limit,
    }


@router.get("/records/filter-values", tags=["Staging"])
def list_record_filter_values(
    source: str,
    resource_type: str,
    filter_field: str,
    db: Session = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, list[str]]:
    """Return distinct filter values without limiting them to the displayed page."""
    _require_source_access(current_user, source, resource_type)
    if filter_field == "secondary_status" and resource_type == "subscription":
        if source.startswith("virtualpos"):
            vp_sources = _vp_src(source)
            subscriptions = db.scalars(select(CSub).where(CSub.source.in_(vp_sources))).all()
        else:
            subscriptions = db.scalars(select(CSub).where(CSub.source == source)).all()
        enrichment = _sub_enrichment(db, subscriptions)
        return {"values": sorted({
            extra["secondary_status"]
            for extra in enrichment.values()
            if extra.get("secondary_status")
        }, key=str.lower)}
    if filter_field != "status":
        raise HTTPException(status_code=422, detail={"code": "unsupported_filter_value_field", "message": "Ese campo no admite valores de filtro."})

    if source.startswith("virtualpos"):
        model = _VP_MODEL.get(resource_type)
        sources = _vp_src(source)
        statement = select(model.status).where(model.source.in_(sources)) if model else None
    elif source == "toku":
        model = _TOKU_MODEL.get(resource_type)
        statement = select(model.status).where(model.source == source) if model else None
    elif source == "payku":
        model = _PAYKU_MODEL.get(resource_type)
        statement = select(model.status).where(model.source == source) if model else None
    else:
        raise HTTPException(status_code=404, detail={"code": "unknown_staging_source", "message": "Origen de registros desconocido."})

    if statement is None:
        raise HTTPException(status_code=422, detail={"code": "invalid_staging_resource", "message": "Tipo de registro no válido."})
    values = db.scalars(statement.where(model.status.isnot(None)).distinct()).all()
    return {"values": sorted({str(value) for value in values if str(value).strip()}, key=str.lower)}


@router.get("/virtualpos/clients/{external_id}", tags=["Staging"])
def virtualpos_client_detail(
    external_id: str,
    db: Session = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
    offset: PaginationOffset = 0,
    limit: PaginationLimit = 50,
) -> dict[str, Any]:
    _require_source_access(current_user, "virtualpos", "client")
    client = db.scalar(
        select(CClient).where(CClient.source.in_(_VP_SRCS), CClient.external_id == external_id)
    )
    if client is None:
        raise HTTPException(status_code=404, detail={"code": "virtualpos_client_not_found", "message": "No se encontró el cliente en VirtualPOS."})

    # Suscripciones relacionadas por RUT — busca en ambas cuentas VP1/VP2
    social_id = client.social_id
    if social_id:
        sub_filters = (CSub.source.in_(_VP_SRCS), CSub.client_social_id == social_id)
        subscriptions = db.scalars(
            select(CSub).where(*sub_filters).order_by(CSub.updated_at.desc()).offset(offset).limit(limit)
        ).all()
        subscription_total = db.scalar(select(func.count()).select_from(CSub).where(*sub_filters)) or 0
        all_sub_ids = db.scalars(select(CSub.external_id).where(*sub_filters)).all()
    else:
        subscriptions = []
        subscription_total = 0
        all_sub_ids = []

    # Cargos relacionados via subscription_external_id
    if all_sub_ids:
        charge_filters = (CCharge.source.in_(_VP_SRCS), CCharge.subscription_external_id.in_(all_sub_ids))
        charges = db.scalars(
            select(CCharge).where(*charge_filters).order_by(CCharge.charge_date.desc()).limit(100)
        ).all()
        charge_total = db.scalar(select(func.count()).select_from(CCharge).where(*charge_filters)) or 0

        payments = _vp_client_payments(db, _VP_SRCS, social_id)
        payment_total = len(payments)
    else:
        charges = []
        charge_total = 0
        payments = _vp_client_payments(db, _VP_SRCS, social_id)
        payment_total = len(payments)

    sub_enrichment = _sub_enrichment(db, list(subscriptions))
    charge_enrichment = _vp_related_extras(db, list(charges), "charge")
    payment_enrichment = _vp_related_extras(db, list(payments), "payment")
    return {
        "client": _cstg(client, "client"),
        "subscriptions": [_cstg(s, "subscription", sub_enrichment.get((s.source, s.external_id))) for s in subscriptions],
        "subscription_total": subscription_total,
        "charges": [_cstg(c, "charge", charge_enrichment.get((c.source, c.external_id))) for c in charges],
        "charge_total": charge_total,
        "payments": [_cstg(p, "payment", payment_enrichment.get((p.source, p.external_id))) for p in payments],
        "payment_total": payment_total,
    }


@router.get("/virtualpos/plans/{external_id}", tags=["Staging"])
def virtualpos_plan_detail(
    external_id: str,
    db: Session = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
    offset: PaginationOffset = 0,
    limit: PaginationLimit = 50,
) -> dict[str, Any]:
    _require_source_access(current_user, "virtualpos", "plan")
    plan = db.scalar(
        select(CPlan).where(CPlan.source.in_(_VP_SRCS), CPlan.external_id == external_id)
    )
    if plan is None:
        raise HTTPException(status_code=404, detail={"code": "virtualpos_plan_not_found", "message": "No se encontró el plan en VirtualPOS."})
    filters = (
        CSub.source == plan.source,
        func.coalesce(CSub.plan_external_id, CSub.raw_payload["plan_id"].astext) == plan.external_id,
    )
    subscriptions = db.scalars(
        select(CSub).where(*filters).order_by(CSub.updated_at.desc()).offset(offset).limit(limit)
    ).all()
    total = db.scalar(select(func.count()).select_from(CSub).where(*filters)) or 0
    sub_enrichment = _sub_enrichment(db, list(subscriptions))
    return {
        "plan": _cstg(plan, "plan"),
        "subscriptions": [_cstg(s, "subscription", sub_enrichment.get((s.source, s.external_id))) for s in subscriptions],
        "subscription_total": total,
    }


@router.get("/virtualpos/subscriptions/{external_id}", tags=["Staging"])
def virtualpos_subscription_detail(
    external_id: str,
    db: Session = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
    offset: PaginationOffset = 0,
    limit: PaginationLimit = 50,
) -> dict[str, Any]:
    _require_source_access(current_user, "virtualpos", "subscription")
    subscription = db.scalar(
        select(CSub).where(CSub.source.in_(_VP_SRCS), CSub.external_id == external_id)
    )
    if subscription is None:
        raise HTTPException(status_code=404, detail={"code": "virtualpos_subscription_not_found", "message": "No se encontró la suscripción en VirtualPOS."})
    filters = (CCharge.source == subscription.source, CCharge.subscription_external_id == subscription.external_id)
    charges = db.scalars(
        select(CCharge)
        .where(*filters)
        .order_by(CCharge.charge_date.desc().nullslast(), CCharge.updated_at.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    total = db.scalar(select(func.count()).select_from(CCharge).where(*filters)) or 0
    raw = subscription.raw_payload or {}
    enrichment = _sub_enrichment(db, [subscription])
    payments = _vp_client_payments(db, [subscription.source], subscription.client_social_id)
    payment_enrichment = _vp_related_extras(db, list(payments), "payment")
    return {
        "subscription": _cstg(subscription, "subscription", enrichment.get((subscription.source, subscription.external_id))),
        "payment_method": raw.get("payment_method"),
        "charges": [_cstg(c, "charge") for c in charges],
        "charge_total": total,
        "payments": [_cstg(p, "payment", payment_enrichment.get((p.source, p.external_id))) for p in payments],
        "payment_total": len(payments),
    }


@router.get("/virtualpos/charges/{external_id}", tags=["Staging"])
def virtualpos_charge_detail(
    external_id: str,
    db: Session = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, Any]:
    _require_source_access(current_user, "virtualpos", "charge")
    charge = db.scalar(
        select(CCharge).where(CCharge.source.in_(_VP_SRCS), CCharge.external_id == external_id)
    )
    if charge is None:
        raise HTTPException(status_code=404, detail={"code": "virtualpos_charge_not_found", "message": "No se encontró el cargo en VirtualPOS."})
    subscription_id = charge.subscription_external_id or (charge.raw_payload or {}).get("suscription_id")
    subscription = db.scalar(
        select(CSub).where(CSub.source == charge.source, CSub.external_id == subscription_id)
    ) if subscription_id else None
    payment_uuid = (charge.raw_payload or {}).get("payment", {}).get("order", {}).get("uuid")
    payments = db.scalars(
        select(CPayment).where(CPayment.source == charge.source, CPayment.external_id == str(payment_uuid))
    ).all() if payment_uuid else []
    payment = payments[0] if len(payments) == 1 else None
    subscription_data, client_data = _vp_subscription_detail_data(db, subscription)
    client_data = client_data or _vp_direct_client_data(db, charge)
    charge_data = _cstg(charge, "charge")
    _add_rejection_text(db, charge_data, charge)
    return {
        "charge": charge_data,
        "subscription": subscription_data,
        "client": client_data,
        "payment": _cstg(payment, "payment") if payment else None,
    }


@router.get("/virtualpos/payments/{external_id}", tags=["Staging"])
def virtualpos_payment_detail(
    external_id: str,
    db: Session = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, Any]:
    _require_source_access(current_user, "virtualpos", "payment")
    payment = db.scalar(
        select(CPayment).where(CPayment.source.in_(_VP_SRCS), CPayment.external_id == external_id)
    )
    if payment is None:
        raise HTTPException(status_code=404, detail={"code": "virtualpos_payment_not_found", "message": "No se encontró el pago en VirtualPOS."})
    charges = db.scalars(
        select(CCharge).where(
            CCharge.source == payment.source,
            CCharge.raw_payload["payment"]["order"]["uuid"].astext == payment.external_id,
        )
    ).all()
    charge = charges[0] if len(charges) == 1 else None
    subscription_id = charge.subscription_external_id or (charge.raw_payload or {}).get("suscription_id") if charge else None
    subscription = db.scalar(
        select(CSub).where(CSub.source == payment.source, CSub.external_id == subscription_id)
    ) if subscription_id else None
    subscription_data, client_data = _vp_subscription_detail_data(db, subscription)
    client_data = client_data or _vp_direct_client_data(db, payment)
    return {
        "payment": _cstg(payment, "payment"),
        "charge": _cstg(charge, "charge") if charge else None,
        "subscription": subscription_data,
        "client": client_data,
    }


def _record_value(record: SourceRecord) -> str:
    return str(record.payload.get("id", record.external_id))


def _relationship_id(value: Any) -> str | None:
    if isinstance(value, dict):
        value = value.get("id")
    return str(value) if value is not None else None


def _matching_records(records: list[SourceRecord], resource_type: str, predicate: Any) -> list[dict[str, Any]]:
    return [_serialize(record) for record in records if record.resource_type == resource_type and predicate(record)]


def _related(label: str, resource_type: str, items: list[dict[str, Any]]) -> dict[str, Any]:
    return {"label": label, "resource_type": resource_type, "items": items}


def _toku_related(record: SourceRecord, records: list[SourceRecord]) -> list[dict[str, Any]]:
    record_id = _record_value(record)
    if record.resource_type == "customer":
        return [
            _related("Subscripciones", "subscription", _matching_records(records, "subscription", lambda item: _relationship_id(item.payload.get("customer")) == record_id)),
            _related("Métodos de pago", "payment_method", _matching_records(records, "payment_method", lambda item: _relationship_id(item.payload.get("customer_id")) == record_id)),
            _related("Deudas", "invoice", _matching_records(records, "invoice", lambda item: _relationship_id(item.payload.get("customer")) == record_id)),
            _related("Transacciones", "transaction", _matching_records(records, "transaction", lambda item: _relationship_id(item.payload.get("customer_id")) == record_id)),
        ]
    if record.resource_type == "subscription":
        return [
            _related("Cliente", "customer", _matching_records(records, "customer", lambda item: _record_value(item) == _relationship_id(record.payload.get("customer")))),
            _related("Métodos de pago", "payment_method", _matching_records(records, "payment_method", lambda item: record_id in item.payload.get("subscription_ids", []) if isinstance(item.payload.get("subscription_ids"), list) else False)),
            _related("Deudas", "invoice", _matching_records(records, "invoice", lambda item: _relationship_id(item.payload.get("subscription")) == record_id)),
            _related("Transacciones", "transaction", _matching_records(records, "transaction", lambda item: _relationship_id(item.payload.get("subscription_id")) == record_id)),
        ]
    if record.resource_type == "payment_method":
        subscription_ids = record.payload.get("subscription_ids", [])
        return [
            _related("Cliente", "customer", _matching_records(records, "customer", lambda item: _record_value(item) == _relationship_id(record.payload.get("customer_id")))),
            _related("Subscripciones", "subscription", _matching_records(records, "subscription", lambda item: _record_value(item) in subscription_ids if isinstance(subscription_ids, list) else False)),
        ]
    if record.resource_type == "invoice":
        return [
            _related("Cliente", "customer", _matching_records(records, "customer", lambda item: _record_value(item) == _relationship_id(record.payload.get("customer")))),
            _related("Subscripción", "subscription", _matching_records(records, "subscription", lambda item: _record_value(item) == _relationship_id(record.payload.get("subscription")))),
        ]
    if record.resource_type == "transaction":
        return [
            _related("Cliente", "customer", _matching_records(records, "customer", lambda item: _record_value(item) == _relationship_id(record.payload.get("customer_id")))),
            _related("Subscripción", "subscription", _matching_records(records, "subscription", lambda item: _record_value(item) == _relationship_id(record.payload.get("subscription_id")))),
        ]
    return []


def _toku_subscription_ids(record: CPaymentMethod) -> list[str]:
    payload = record.raw_payload or {}
    values = payload.get("subscription_ids")
    if not isinstance(values, list):
        method = payload.get("payment_method")
        values = method.get("subscription_ids") if isinstance(method, dict) else []
    return [str(value) for value in values if value is not None] if isinstance(values, list) else []


def _toku_transaction_subscription_ids(record: CPayment) -> list[str]:
    payload = record.raw_payload or {}
    values: list[Any] = [payload.get("subscription_id")]
    if isinstance(payload.get("transaction"), dict):
        values.append(payload["transaction"].get("subscription_id"))
    intents = payload.get("payment_intents")
    if isinstance(intents, list):
        values.extend(intent.get("id_subscription") for intent in intents if isinstance(intent, dict))
    return [subscription_id for value in values if (subscription_id := _relationship_id(value))]


def _toku_transaction_subscription_id(record: CPayment) -> str | None:
    subscription_ids = _toku_transaction_subscription_ids(record)
    return subscription_ids[0] if subscription_ids else None


def _toku_transaction_payment_method_id(record: CPayment) -> str | None:
    payload = record.raw_payload or {}
    transaction = payload.get("transaction") if isinstance(payload.get("transaction"), dict) else payload
    return _relationship_id(transaction.get("payment_method_id") or transaction.get("payment_method"))


def _toku_invoice_subscription_id(record: CCharge) -> str | None:
    payload = record.raw_payload or {}
    return record.subscription_external_id or _relationship_id(payload.get("subscription"))


def _normalized_rut(value: Any) -> str | None:
    normalized = re.sub(r"[^0-9kK]", "", str(value or "")).upper()
    return normalized or None


def _toku_record_ruts(record: Any) -> set[str]:
    payload = record.raw_payload or {}
    customer = payload.get("customer") if isinstance(payload.get("customer"), dict) else {}
    values = (
        getattr(record, "social_id", None),
        getattr(record, "client_social_id", None),
        payload.get("government_id"),
        payload.get("rut"),
        customer.get("government_id"),
        customer.get("rut"),
    )
    return {rut for value in values if (rut := _normalized_rut(value))}


def _toku_record_customer_ids(record: Any) -> set[str]:
    payload = record.raw_payload or {}
    transaction = payload.get("transaction") if isinstance(payload.get("transaction"), dict) else {}
    values = (
        getattr(record, "client_external_id", None),
        payload.get("customer_id"),
        payload.get("customer"),
        transaction.get("customer_id"),
        transaction.get("customer"),
    )
    return {customer_id for value in values if (customer_id := _relationship_id(value))}


def _centralized_items(records: list[Any], resource_type: str) -> list[dict[str, Any]]:
    return [_cstg(record, resource_type) for record in records]


def _toku_centralized_related(record: Any, resource_type: str, db: Session) -> list[dict[str, Any]]:
    customers = db.scalars(select(CClient).where(CClient.source == "toku")).all()
    subscriptions = db.scalars(select(CSub).where(CSub.source == "toku")).all()
    methods = db.scalars(select(CPaymentMethod).where(CPaymentMethod.source == "toku")).all()
    invoices = db.scalars(select(CCharge).where(CCharge.source == "toku")).all()
    transactions = db.scalars(select(CPayment).where(CPayment.source == "toku")).all()
    record_id = record.external_id

    if resource_type == "customer":
        customer_ruts = _toku_record_ruts(record)
        customer_subscriptions = [
            item
            for item in subscriptions
            if record_id in _toku_record_customer_ids(item)
            or bool(customer_ruts & _toku_record_ruts(item))
        ]
        subscription_ids = {item.external_id for item in customer_subscriptions}
        customer_methods = [
            item
            for item in methods
            if record_id in _toku_record_customer_ids(item)
            or bool(customer_ruts & _toku_record_ruts(item))
        ]
        method_ids = {item.external_id for item in customer_methods}
        return [
            _related("Subscripciones", "subscription", _centralized_items(customer_subscriptions, "subscription")),
            _related("Métodos de pago", "payment_method", _centralized_items(customer_methods, "payment_method")),
            _related("Deudas", "invoice", _centralized_items([
                item for item in invoices
                if record_id in _toku_record_customer_ids(item)
                or _toku_invoice_subscription_id(item) in subscription_ids
            ], "invoice")),
            _related("Transacciones", "transaction", _centralized_items([
                item for item in transactions
                if record_id in _toku_record_customer_ids(item)
                or _toku_transaction_payment_method_id(item) in method_ids
            ], "transaction")),
        ]
    if resource_type == "subscription":
        return [
            _related("Cliente", "customer", _centralized_items([item for item in customers if item.external_id == record.client_external_id], "customer")),
            _related("Métodos de pago", "payment_method", _centralized_items([item for item in methods if record_id in _toku_subscription_ids(item)], "payment_method")),
            _related("Deudas", "invoice", _centralized_items([item for item in invoices if _toku_invoice_subscription_id(item) == record_id], "invoice")),
            _related("Transacciones", "transaction", _centralized_items([item for item in transactions if record_id in _toku_transaction_subscription_ids(item)], "transaction")),
        ]
    if resource_type == "payment_method":
        subscription_ids = _toku_subscription_ids(record)
        return [
            _related("Cliente", "customer", _centralized_items([item for item in customers if item.external_id == record.client_external_id], "customer")),
            _related("Subscripciones", "subscription", _centralized_items([item for item in subscriptions if item.external_id in subscription_ids], "subscription")),
        ]
    if resource_type == "invoice":
        return [
            _related("Cliente", "customer", _centralized_items([item for item in customers if item.external_id == record.client_external_id], "customer")),
            _related("Subscripción", "subscription", _centralized_items([item for item in subscriptions if item.external_id == record.subscription_external_id], "subscription")),
        ]
    if resource_type == "transaction":
        subscription_id = _toku_transaction_subscription_id(record)
        return [
            _related("Cliente", "customer", _centralized_items([item for item in customers if item.external_id == record.client_external_id], "customer")),
            _related("Subscripción", "subscription", _centralized_items([item for item in subscriptions if item.external_id == subscription_id], "subscription")),
        ]
    return []


def _payku_related(record: SourceRecord, records: list[SourceRecord]) -> list[dict[str, Any]]:
    record_id = _record_value(record)
    if record.resource_type == "client":
        return [_related("Suscripciones", "subscription", _matching_records(records, "subscription", lambda item: _relationship_id(item.payload.get("client")) == record_id))]
    if record.resource_type == "plan":
        return [_related("Suscripciones", "subscription", _matching_records(records, "subscription", lambda item: _relationship_id(item.payload.get("plan")) == record_id))]
    if record.resource_type == "subscription":
        return [
            _related("Cliente", "client", _matching_records(records, "client", lambda item: _record_value(item) == _relationship_id(record.payload.get("client")))),
            _related("Plan", "plan", _matching_records(records, "plan", lambda item: _record_value(item) == _relationship_id(record.payload.get("plan")))),
        ]
    return []


def _payku_transaction_subscription_ids(record: CPayment) -> list[str]:
    payload = record.raw_payload or {}
    values = payload.get("subscriptions")
    if values is None and isinstance(payload.get("transaction"), dict):
        values = payload["transaction"].get("subscriptions")
    if values is None:
        values = payload.get("subscription")
    if values is None:
        values = payload.get("subscription_id")
    if not isinstance(values, list):
        values = [values]
    return [item_id for value in values if (item_id := _relationship_id(value)) is not None]


def _payku_centralized_related(record: Any, resource_type: str, db: Session) -> list[dict[str, Any]]:
    clients = db.scalars(select(CClient).where(CClient.source == "payku")).all()
    plans = db.scalars(select(CPlan).where(CPlan.source == "payku")).all()
    subscriptions = db.scalars(select(CSub).where(CSub.source == "payku")).all()
    transactions = db.scalars(select(CPayment).where(CPayment.source == "payku")).all()
    record_id = record.external_id

    if resource_type == "client":
        return [_related("Suscripciones", "subscription", _centralized_items(
            [item for item in subscriptions if item.client_external_id == record_id], "subscription"
        ))]
    if resource_type == "plan":
        return [_related("Suscripciones", "subscription", _centralized_items(
            [item for item in subscriptions if item.plan_external_id == record_id], "subscription"
        ))]
    if resource_type == "subscription":
        return [
            _related("Cliente", "client", _centralized_items(
                [item for item in clients if item.external_id == record.client_external_id], "client"
            )),
            _related("Plan", "plan", _centralized_items(
                [item for item in plans if item.external_id == record.plan_external_id], "plan"
            )),
            _related("Transacciones", "transaction", _centralized_items(
                [item for item in transactions if record_id in _payku_transaction_subscription_ids(item)], "transaction"
            )),
        ]
    if resource_type == "transaction":
        subscription_ids = _payku_transaction_subscription_ids(record)
        return [_related("Suscripciones", "subscription", _centralized_items(
            [item for item in subscriptions if item.external_id in subscription_ids], "subscription"
        ))]
    return []


@router.get("/dashboard/general", dependencies=[Depends(require_permissions("dashboard.view"))], tags=["Staging"])
def general_dashboard(db: Session = Depends(get_db)) -> dict[str, Any]:  # noqa: B008
    """Aggregate operational metrics from every centralized channel."""
    return _general_dashboard(db)


_CHANNEL_LABEL: dict[str, str] = {
    "virtualpos": "VirtualPOS",
    "toku": "Toku",
    "payku": "Payku",
    "tch": "TCH",
}


@router.get("/dashboard/channel/{source}", dependencies=[Depends(require_permissions("dashboard.view"))], tags=["Staging"])
def centralized_channel_dashboard(source: str, db: Session = Depends(get_db)) -> dict[str, Any]:  # noqa: B008
    """Aggregate centralized operational metrics filtered to a single channel."""
    if source not in _CHANNEL_LABEL:
        raise HTTPException(status_code=404, detail={"code": "unknown_channel", "message": f"Canal desconocido: {source}. Válidos: {', '.join(_CHANNEL_LABEL)}"})
    label = _CHANNEL_LABEL[source]
    data = _general_dashboard(db)
    channel_row = next((c for c in data["channels"] if c["source"] == label), None)
    return {
        "channel": label,
        "clients": channel_row["clients"] if channel_row else 0,
        "subscriptions": {
            "active": channel_row["active_subscriptions"] if channel_row else 0,
            "amount": 0,
        },
        "transactions": {
            "accepted": channel_row["accepted"] if channel_row else 0,
            "amount": channel_row["amount"] if channel_row else 0,
        },
        "transactions_monthly": [e for e in data["transactions_monthly"] if e["status"] == label],
        "activations_monthly": [e for e in data["activations_monthly"] if e["status"] == label],
        "cancellations_monthly": [e for e in data["cancellations_monthly"] if e["status"] == label],
        "debts_monthly": [e for e in data["debts_monthly"] if e["status"] == label],
        "transactions_effective_monthly": [e for e in data["transactions_effective_monthly"] if e["status"] == label],
        "pending_payments": data.get("pending_payments"),
        "sync_success_rate_pct": data.get("sync_success_rate_pct"),
        "churn_rate_pct": data.get("churn_rate_pct"),
        "alerts": [a for a in (data.get("alerts") or []) if a.get("canal") in (label, "Consolidado")],
    }


@router.get("/dashboard/general/clients", dependencies=[Depends(require_permissions("dashboard.view"))], tags=["Staging"])
def general_clients(
    db: Session = Depends(get_db),  # noqa: B008
    query: str | None = None,
    filter_field: MemberFilterField = "all",
    offset: PaginationOffset = 0,
    limit: PaginationLimit = 50,
    channel: Annotated[MemberChannel | None, Query(alias="canal")] = None,
    status: MemberStatus | None = None,
) -> dict[str, Any]:
    # UX-10 (transitorio): paginado en SQL; filtros de canal (`canal`) y de estado (con/sin suscripcion activa).
    items, total = _general_clients_page(db, query, filter_field, offset, limit, channel, status)
    return {"items": items, "total": total, "offset": offset, "limit": limit}


@router.get("/dashboard/general/subscriptions", dependencies=[Depends(require_permissions("dashboard.view"))], tags=["Staging"])
def general_subscriptions(
    db: Session = Depends(get_db),  # noqa: B008
    query: str | None = None,
    filter_field: Literal["all", "id", "rut", "client", "platform", "status"] = "all",
    offset: PaginationOffset = 0,
    limit: PaginationLimit = 50,
) -> dict[str, Any]:
    items = _general_subscriptions(db, query, filter_field)
    return {"items": items[offset : offset + limit], "total": len(items), "offset": offset, "limit": limit}


@router.get("/dashboard/general/clients/{rut}", dependencies=[Depends(require_permissions("dashboard.view"))], tags=["Staging"])
def general_client_detail(
    rut: str,
    db: Session = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, Any]:
    if not _member_exists(db, rut):
        raise HTTPException(status_code=404, detail={"code": "client_not_found", "message": "Cliente no encontrado."})
    return _general_client_detail(db, rut, _contact_channels(current_user))


@router.get("/{source}/{resource_type}/{external_id}", tags=["Staging"])
def provider_record_detail(
    source: str,
    resource_type: str,
    external_id: str,
    db: Session = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, Any]:
    allowed_resources = {
        "toku": {"customer", "subscription", "payment_method", "invoice", "transaction"},
        "payku": {"client", "plan", "subscription", "transaction"},
    }
    if resource_type not in allowed_resources.get(source, set()):
        raise HTTPException(status_code=404, detail={"code": "unknown_staging_resource", "message": "Tipo de registro desconocido."})
    _require_source_access(current_user, source, resource_type)
    if source == "toku":
        model = _TOKU_MODEL[resource_type]
        record = db.scalar(select(model).where(model.source == "toku", model.external_id == external_id))
        if record is None:
            raise HTTPException(status_code=404, detail={"code": "staging_record_not_found", "message": "Registro no encontrado."})
        related = _toku_centralized_related(record, resource_type, db)
        extra = _sub_enrichment(db, [record]).get((record.source, record.external_id)) if resource_type == "subscription" else None
        data = _cstg(record, resource_type, extra)
        if resource_type == "invoice":
            _add_rejection_text(db, data, record)
        return {"record": data, "related": _permitted_related(current_user, source, related)}
    if source == "payku":
        model = _PAYKU_MODEL[resource_type]
        record = db.scalar(select(model).where(model.source == "payku", model.external_id == external_id))
        if record is None:
            raise HTTPException(status_code=404, detail={"code": "staging_record_not_found", "message": "Registro no encontrado."})
        related = _payku_centralized_related(record, resource_type, db)
        extra = _sub_enrichment(db, [record], "payku").get((record.source, record.external_id)) if resource_type == "subscription" else None
        return {"record": _cstg(record, resource_type, extra), "related": _permitted_related(current_user, source, related)}
    records = db.scalars(select(SourceRecord).where(SourceRecord.source == source)).all()
    record = next((item for item in records if item.resource_type == resource_type and item.external_id == external_id), None)
    if record is None:
        raise HTTPException(status_code=404, detail={"code": "staging_record_not_found", "message": "Registro no encontrado."})
    related = _toku_related(record, records) if source == "toku" else _payku_related(record, records)
    return {"record": _serialize(record), "related": _permitted_related(current_user, source, related)}


@router.get("/summary", dependencies=[Depends(require_permissions("dashboard.view"))], tags=["Staging"])
def staging_summary(db: Session = Depends(get_db)) -> dict[str, list[dict[str, Any]]]:  # noqa: B008
    sources = []
    for source in SOURCES:
        if source == "toku":
            resource_counts = {
                resource: db.scalar(select(func.count()).select_from(model).where(model.source == source)) or 0
                for resource, model in _TOKU_MODEL.items()
            }
        elif source == "payku":
            resource_counts = {
                resource: db.scalar(select(func.count()).select_from(model).where(model.source == source)) or 0
                for resource, model in _PAYKU_MODEL.items()
            }
        else:  # virtualpos
            resource_counts = {
                rtype: db.scalar(
                    select(func.count()).select_from(model).where(model.source.in_(_VP_SRCS))
                ) or 0
                for rtype, model in _VP_MODEL.items()
            }
        vp_sources = _VP_SRCS if source == "virtualpos" else (source,)
        latest_run = db.scalars(
            select(SyncRun).where(SyncRun.source.in_(vp_sources)).order_by(SyncRun.started_at.desc()).limit(1)
        ).first()
        sources.append(
            {
                "source": source,
                "records": sum(resource_counts.values()),
                "resources": resource_counts,
                "last_sync": (
                    {
                        "id": str(latest_run.id),
                        "status": latest_run.status,
                        "started_at": latest_run.started_at,
                        "finished_at": latest_run.finished_at,
                        "records_processed": latest_run.records_processed,
                    }
                    if latest_run
                    else None
                ),
            }
        )
    return {"sources": sources}


@router.get("/dashboard/{source}/alerts/{alert_id}", tags=["Staging"])
def channel_alert_detail(
    source: str,
    alert_id: str,
    db: Session = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, Any]:
    """Devuelve el listado de suscripciones que componen una alerta operativa de VirtualPOS."""
    _require_source_access(current_user, source)
    if not source.startswith("virtualpos"):
        raise HTTPException(status_code=404, detail={"code": "alert_detail_virtualpos_only", "message": "Detalle de alertas solo disponible para VirtualPOS"})

    sources = _vp_src(source)
    today = datetime.now(tz=timezone.utc).date()

    if alert_id == "sin-cobro-reciente":
        six_months_ago = str(today - timedelta(days=182))
        recently_paid_set = set(
            db.execute(
                select(CCharge.subscription_external_id)
                .where(
                    CCharge.source.in_(sources),
                    CCharge.subscription_external_id.isnot(None),
                    func.lower(CCharge.status).in_(tuple(_PAID_STATUSES_GEN)),
                    CCharge.charge_date >= six_months_ago,
                )
                .distinct()
            ).scalars().all()
        )
        last_charge_map = dict(
            db.execute(
                select(CCharge.subscription_external_id, func.max(CCharge.charge_date).label("ld"))
                .where(
                    CCharge.source.in_(sources),
                    CCharge.subscription_external_id.isnot(None),
                    func.lower(CCharge.status).in_(tuple(_PAID_STATUSES_GEN)),
                )
                .group_by(CCharge.subscription_external_id)
            ).all()
        )
        stmt = (
            select(CSub.external_id, CSub.client_social_id, CSub.status, CSub.amount, CSub.suscription_date)
            .where(CSub.source.in_(sources), func.lower(CSub.status).in_(tuple(_ACTIVE_STATUSES)))
        )
        if recently_paid_set:
            stmt = stmt.where(CSub.external_id.notin_(recently_paid_set))
        rows = db.execute(stmt.order_by(CSub.suscription_date.desc().nullslast())).all()
        items = [
            {
                "external_id": r[0],
                "rut": r[1],
                "status": r[2],
                "amount": _amount(r[3]),
                "suscription_date": r[4],
                "ultimo_cobro": last_charge_map.get(r[0]),
            }
            for r in rows
        ]
        return {"items": items, "total": len(items)}

    if alert_id == "racha-rechazos":
        reject_kw = {"rechazad", "rejected", "fail", "unpaid"}
        three_months_ago = str(today - timedelta(days=91))
        streak_rows = db.execute(
            select(CCharge.subscription_external_id, CCharge.status, CCharge.charge_date)
            .select_from(CCharge)
            .join(
                CSub,
                and_(
                    CSub.source.in_(sources),
                    CSub.external_id == CCharge.subscription_external_id,
                    func.lower(CSub.status) == "activa",
                ),
            )
            .where(CCharge.source.in_(sources), CCharge.charge_date >= three_months_ago)
            .order_by(CCharge.subscription_external_id, CCharge.charge_date.desc().nullslast())
        ).all()
        last_charges_detail: defaultdict[str, list[tuple[str, str]]] = defaultdict(list)
        for sub_id, status, charge_date in streak_rows:
            if len(last_charges_detail[sub_id]) < 3:
                last_charges_detail[sub_id].append((str(status or ""), str(charge_date or "")))
        streak_ids = {
            sub_id for sub_id, hist in last_charges_detail.items()
            if len(hist) >= 2 and all(any(k in h[0].lower() for k in reject_kw) for h in hist)
        }
        if not streak_ids:
            return {"items": [], "total": 0}
        last_paid_map = dict(
            db.execute(
                select(CCharge.subscription_external_id, func.max(CCharge.charge_date).label("ld"))
                .where(
                    CCharge.source.in_(sources),
                    CCharge.subscription_external_id.in_(streak_ids),
                    func.lower(CCharge.status).in_(tuple(_PAID_STATUSES_GEN)),
                )
                .group_by(CCharge.subscription_external_id)
            ).all()
        )
        rows = db.execute(
            select(CSub.external_id, CSub.client_social_id, CSub.status, CSub.amount, CSub.suscription_date)
            .where(CSub.source.in_(sources), CSub.external_id.in_(streak_ids))
            .order_by(CSub.suscription_date.desc().nullslast())
        ).all()
        items = [
            {
                "external_id": r[0],
                "rut": r[1],
                "status": r[2],
                "amount": _amount(r[3]),
                "suscription_date": r[4],
                "ultimo_cobro": last_paid_map.get(r[0]),
                "ultimo_estado": (last_charges_detail[r[0]] or [("", "")])[0][0] or None,
            }
            for r in rows
        ]
        return {"items": items, "total": len(items)}

    if alert_id == "suscripciones-fallidas":
        rows = db.execute(
            select(CSub.external_id, CSub.client_social_id, CSub.status, CSub.amount, CSub.suscription_date)
            .where(CSub.source.in_(sources), func.upper(CSub.status) == "SUSCRIPCION_FALLIDA")
            .order_by(CSub.client_social_id, CSub.suscription_date.desc().nullslast())
        ).all()
        # Agrupa por RUT; guarda el intento más reciente por persona
        seen: dict[str, dict[str, Any]] = {}
        attempts: dict[str, int] = {}
        for ext_id, rut, status, amount, sus_date in rows:
            key = rut if rut else ext_id
            attempts[key] = attempts.get(key, 0) + 1
            if key not in seen:
                seen[key] = {
                    "external_id": ext_id,
                    "rut": rut,
                    "status": status,
                    "amount": _amount(amount),
                    "suscription_date": sus_date,
                }
        items = [{**v, "intentos": attempts[k]} for k, v in seen.items()]
        return {"items": items, "total": len(items)}

    raise HTTPException(status_code=404, detail={"code": "unknown_alert_type", "message": f"Tipo de alerta '{alert_id}' no reconocido"})


@router.get("/dashboard/{source}", tags=["Staging"])
def channel_dashboard(
    source: str,
    db: Session = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, Any]:
    _require_source_access(current_user, source)
    if source.startswith("virtualpos"):
        return _vp_centralized_dashboard(source, db)
    if source == "toku":
        return _toku_centralized_dashboard(db)
    if source == "payku":
        return _payku_centralized_dashboard(db)
    if source not in SOURCES:
        raise HTTPException(status_code=404, detail={"code": "unknown_staging_source", "message": "Origen de registros desconocido."})

    records = db.scalars(select(SourceRecord).where(SourceRecord.source == source)).all()
    resource_counts = Counter(record.resource_type for record in records)
    resource_amounts: dict[str, float] = defaultdict(float)
    status_counts: Counter[tuple[str, str]] = Counter()
    activity_by_month: dict[tuple[int, int], dict[str, float]] = defaultdict(lambda: {"count": 0, "amount": 0})
    activity_resource, date_path, amount_path, _ = ACTIVITY_FIELDS[source]

    for record in records:
        amount_value = _payload_value(record.payload, ("amount",))
        if amount_value is None:
            amount_value = _payload_value(record.payload, ("order", "amount"))
        if amount_value is not None:
            resource_amounts[record.resource_type] += _amount(amount_value)
        status = _payload_value(record.payload, ("status",))
        if status is None:
            status = _payload_value(record.payload, ("order", "status"))
        if status is not None:
            status_counts[(record.resource_type, str(status))] += 1
        if record.resource_type != activity_resource:
            continue
        month = _month(_payload_value(record.payload, date_path))
        if month is None:
            continue
        activity = activity_by_month[month]
        activity["count"] += 1
        activity["amount"] += _amount(_payload_value(record.payload, amount_path))

    latest_run = db.scalars(
        select(SyncRun).where(SyncRun.source == source).order_by(SyncRun.started_at.desc()).limit(1)
    ).first()
    activity = [
        {"year": year, "month": month, "count": int(values["count"]), "amount": values["amount"]}
        for (year, month), values in sorted(activity_by_month.items())
    ]
    extended: dict[str, Any] = {}
    if source == "virtualpos":
        extended = _vp_extended_data(records)
    elif source == "toku":
        extended = _toku_extended_data(records)
    elif source == "payku":
        extended = _payku_extended_data(records)
    return {
        "source": source,
        "records": len(records),
        "resources": dict(resource_counts),
        "resource_amounts": {resource: round(total, 2) for resource, total in resource_amounts.items()},
        "statuses": [
            {"resource": resource, "status": status, "count": count}
            for (resource, status), count in sorted(status_counts.items())
        ],
        "activity_resource": activity_resource,
        "activity": activity,
        "years": sorted({entry["year"] for entry in activity}, reverse=True),
        "last_sync": (
            {
                "status": latest_run.status,
                "started_at": latest_run.started_at,
                "finished_at": latest_run.finished_at,
                "records_processed": latest_run.records_processed,
            }
            if latest_run
            else None
        ),
        **extended,
    }


@router.post(
    "/sync/{source}",
    dependencies=[Depends(require_permissions("sync.run")), Depends(require_csrf)],
    tags=["Staging"],
)
async def trigger_channel_sync(
    source: str,
    db: Session = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, Any]:
    _require_source_access(current_user, source)
    if source not in SOURCES:
        raise HTTPException(status_code=404, detail={"code": "unknown_staging_source", "message": "Origen de registros desconocido."})

    if source in ("virtualpos", "toku", "payku") and not settings.channel_enabled(source):
        raise HTTPException(status_code=409, detail={"code": "channel_disabled", "message": f"El canal {source} está deshabilitado en {settings.env_mode}."})
    _sync_fn = {"virtualpos": sync_virtualpos, "toku": sync_toku, "payku": sync_payku}
    run = await _sync_fn[source](db)
    consolidate_to_centralized(db, [source])
    return {
        "run_id": str(run.id),
        "status": run.status,
        "records_processed": run.records_processed,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "error_message": run.error_message,
    }
