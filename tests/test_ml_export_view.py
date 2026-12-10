"""ML-PRIV-01: la vista `ml_export.rejection_events` y el rol `ml_export_reader` (migraciones 20261209_0086 y 0087).

Datos 100 % sintéticos dentro de una transacción que se revierte. Comprueba que:
- el rol lee la vista y NO puede leer tablas base ni la clave HMAC;
- la vista une los cuatro canales sin duplicar lo que el ETL ya proyectó;
- no sale nada personal ni crudo (ids externos, glosa, un RUT de prueba);
- intento, resultado a 30 días y ventana abierta se calculan bien;
- sin clave, la vista no entrega filas;
- la glosa normalizada solo sale si es común a 10 clientes o más (0087).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError

from app.db.session import engine
from app.ml.export_reader import (
    EXPORT_COLUMNS,
    ExportGuardError,
    check_columns,
    check_session,
    iter_events,
)

KEY = bytes(range(32))
FAKE_RUT = "11.111.111-1"
NOW = datetime.now(UTC)


def _id() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture
def conn():
    with engine.connect() as connection:
        trans = connection.begin()
        try:
            yield connection
        finally:
            trans.rollback()


def _seed(conn) -> dict[str, uuid.UUID]:
    ids = {name: _id() for name in ("client", "sub_tk", "ch_tk", "ch_vp", "ch_pk", "sub_tch")}
    conn.execute(text("INSERT INTO core_clients (id) VALUES (:c)"), {"c": ids["client"]})
    conn.execute(text("""INSERT INTO core_subscriptions (id, client_id, source, external_id) VALUES
        (:s1, :c, 'toku', 'tk-sub-secreto'), (:s2, NULL, 'tch', 'tch-sub-secreto')"""),
        {"s1": ids["sub_tk"], "s2": ids["sub_tch"], "c": ids["client"]})
    conn.execute(text("""INSERT INTO core_charges (id, subscription_id, source, external_id, due_at, amount, currency,
            latest_rejection_code, latest_rejection_reason, latest_rejection_at) VALUES
        (:tk, :s1, 'toku', 'tk-ch-secreto', :due, 12000, 'CLP', NULL, NULL, NULL),
        (:vp, NULL, 'virtualpos', 'vp-ch-secreto', :due, 4000, 'CLP', NULL, NULL, NULL),
        (:pk, NULL, 'payku', 'pk-ch-secreto', :due, 60000, 'CLP', 'REJECT', 'Rechazo de transacción.', :old)"""),
        {"tk": ids["ch_tk"], "vp": ids["ch_vp"], "pk": ids["ch_pk"], "s1": ids["sub_tk"],
         "due": NOW - timedelta(days=62), "old": NOW - timedelta(days=60)})
    conn.execute(text("""INSERT INTO core_payments (id, subscription_id, charge_id, source, external_id, source_status,
            occurred_at, amount, currency, rejection_code, rejection_reason, rejection_reported_at) VALUES
        (:p1, :s1, :tk, 'toku', 'tk-pay-1', 'rechazado', :d60, 12000, 'CLP', 'TEPSP1001',
            :glosa, :d60),
        (:p2, :s1, :tk, 'toku', 'tk-pay-2', 'rechazado', :d55, 12000, 'CLP', 'TEPSP1001', NULL, :d55),
        (:p3, :s1, :tk, 'toku', 'tk-pay-3', 'pagado', :d50, 12000, 'CLP', NULL, NULL, NULL),
        (:p4, :s2, NULL, 'tch', 'tch-pay-1', 'rechazado', :d40, 8000, 'CLP', NULL, 'Fondos insuficientes', NULL),
        (:p5, :s2, NULL, 'tch', 'tch-pay-2', 'rechazado', :d5, 8000, 'CLP', NULL, 'Fondos insuficientes', NULL),
        (:p6, NULL, :vp, 'virtualpos', 'vp-pay-proyectado', 'rechazado', :d45, 4000, 'CLP', '-6', 'Rechazo general', :d45)
        """),
        {"p1": _id(), "p2": _id(), "p3": _id(), "p4": _id(), "p5": _id(), "p6": _id(),
         "s1": ids["sub_tk"], "s2": ids["sub_tch"], "tk": ids["ch_tk"], "vp": ids["ch_vp"],
         "glosa": f"[51] Fondos insuficientes RUT {FAKE_RUT}",
         "d60": NOW - timedelta(days=60), "d55": NOW - timedelta(days=55), "d50": NOW - timedelta(days=50),
         "d45": NOW - timedelta(days=45), "d40": NOW - timedelta(days=40), "d5": NOW - timedelta(days=5)})
    # Glosas VP capturadas: una ya proyectada en core_payments (no debe duplicarse) y otra sin pago (debe salir).
    conn.execute(text("""INSERT INTO payment_rejection_details (id, source, charge_external_id, payment_external_id,
            code, reason, amount, rejected_at, capture_source) VALUES
        (:d1, 'virtualpos', 'vp-ch-secreto', 'vp-pay-proyectado', '-6', 'Rechazo general', 4000, :d45, 'api_charges'),
        (:d2, 'virtualpos', 'vp-ch-secreto', NULL, '-8', 'Tarjeta expirada', 4000, :d44, 'api_charges'),
        (:d3, 'virtualpos', 'vp-ch-secreto', 'vp-marcador', '', NULL, 4000, :d44, 'api_charges')"""),
        {"d1": _id(), "d2": _id(), "d3": _id(), "d45": NOW - timedelta(days=45), "d44": NOW - timedelta(days=44)})
    return ids


def _set_key(conn) -> None:
    conn.execute(text("INSERT INTO ml_export_private.hmac_key (id, key) VALUES (1, :k) "
                      "ON CONFLICT (id) DO UPDATE SET key = EXCLUDED.key"), {"k": KEY})


def _rows(conn) -> list[dict]:
    result = conn.execute(text("SELECT * FROM ml_export.rejection_events"))
    return [dict(r._mapping) for r in result]


def test_view_columns_match_the_contract(conn) -> None:
    cols = conn.execute(text("""SELECT column_name FROM information_schema.columns
        WHERE table_schema = 'ml_export' AND table_name = 'rejection_events' ORDER BY ordinal_position""")).scalars()
    names = tuple(cols)
    assert names == EXPORT_COLUMNS
    check_columns(names)


def test_reader_role_reads_only_the_view(conn) -> None:
    _seed(conn)
    _set_key(conn)
    # Como en una base normal, `public` es visible para todos (USAGE a PUBLIC): la barrera debe ser la tabla.
    conn.execute(text("GRANT USAGE ON SCHEMA public TO PUBLIC"))
    conn.execute(text("SET LOCAL ROLE ml_export_reader"))
    assert len(_rows(conn)) > 0
    # Con nombre calificado: así falla por permisos y no por el search_path del rol.
    for table in ("public.core_payments", "public.core_charges", "public.core_subscriptions", "public.core_clients",
                  "public.payment_rejection_details", "public.core_client_attributes", "ml_export_private.hmac_key"):
        nested = conn.begin_nested()
        with pytest.raises((ProgrammingError, DBAPIError)) as exc:
            conn.execute(text(f"SELECT 1 FROM {table} LIMIT 1"))
        assert "permission denied" in str(exc.value).lower()
        nested.rollback()
    readable = conn.execute(text("""SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname IN ('public', 'ml_export_private') AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
        AND has_table_privilege(current_user, c.oid, 'SELECT')""")).scalar()
    assert readable == 0
    check_session(conn.connection.dbapi_connection)
    exported = list(iter_events(conn.connection.dbapi_connection))
    assert exported and set(exported[0]) == set(EXPORT_COLUMNS)


def test_owner_session_is_rejected_by_the_reader_guard(conn) -> None:
    # La sesión de pruebas es dueña de las tablas: la guarda debe negarse a exportar con ella.
    with pytest.raises(ExportGuardError):
        check_session(conn.connection.dbapi_connection)


def test_view_unites_the_four_channels_without_duplicates_or_raw_data(conn) -> None:
    _seed(conn)
    _set_key(conn)
    rows = _rows(conn)
    by_channel: dict[str, list[dict]] = {}
    for row in rows:
        by_channel.setdefault(row["channel"], []).append(row)
    assert set(by_channel) == {"virtualpos", "toku", "payku", "tch"}
    # VP: el pago proyectado (-6) una vez + la glosa sin pago (-8); el marcador vacío no cuenta.
    assert sorted(r["rejection_code"] for r in by_channel["virtualpos"]) == ["-6", "-8"]
    assert {r["evidence_origin"] for r in by_channel["virtualpos"]} == {"payment", "detail"}
    assert [r["evidence_origin"] for r in by_channel["payku"]] == ["charge"]
    assert len(by_channel["toku"]) == 2 and len(by_channel["tch"]) == 2
    dump = repr(rows)
    for secret in ("secreto", "tk-pay", "vp-pay", "Fondos", "Rechazo", FAKE_RUT, "11111111"):
        assert secret not in dump
    for row in rows:
        assert len(row["event_pseudo_id"]) == 64
        assert row["amount_band"] in {"0-4999", "5000-9999", "10000-19999", "20000-49999", "50000+"}


def test_attempts_and_thirty_day_outcome(conn) -> None:
    _seed(conn)
    _set_key(conn)
    rows = _rows(conn)
    toku = sorted((r for r in rows if r["channel"] == "toku"), key=lambda r: r["rejected_on"])
    assert [r["attempt_number"] for r in toku] == [1, 2]
    assert len({r["episode_pseudo_id"] for r in toku}) == 1
    assert all(r["recovered_30d"] is True for r in toku)  # pagado 10 y 5 días después
    assert toku[0]["days_from_due"] == 2
    assert toku[0]["client_pseudo_id"] is not None and toku[0]["has_reason"] is True
    tch = sorted((r for r in rows if r["channel"] == "tch"), key=lambda r: r["rejected_on"])
    assert tch[0]["recovered_30d"] is False and tch[0]["outcome_observable"] is True
    assert tch[1]["recovered_30d"] is None and tch[1]["outcome_observable"] is False  # ventana aún abierta
    assert tch[0]["reason_hmac"] == tch[1]["reason_hmac"]  # misma glosa, mismo HMAC
    payku = next(r for r in rows if r["channel"] == "payku")
    assert payku["recovered_30d"] is False and payku["amount_band"] == "50000+"


def test_pseudonyms_depend_on_the_private_key(conn) -> None:
    _seed(conn)
    _set_key(conn)
    first = {r["event_pseudo_id"] for r in _rows(conn)}
    conn.execute(text("UPDATE ml_export_private.hmac_key SET key = :k"), {"k": bytes(reversed(range(32)))})
    second = {r["event_pseudo_id"] for r in _rows(conn)}
    assert first and second and not first & second


def test_without_key_the_view_returns_nothing(conn) -> None:
    _seed(conn)
    conn.execute(text("DELETE FROM ml_export_private.hmac_key"))
    assert _rows(conn) == []


def test_forbidden_column_names_are_rejected() -> None:
    with pytest.raises(ExportGuardError):
        check_columns((*EXPORT_COLUMNS, "client_rut"))
    with pytest.raises(ExportGuardError):
        check_columns(EXPORT_COLUMNS[:-1])


def _seed_common_reason(conn, clients: int, reason: str, source: str = "toku") -> None:
    for i in range(clients):
        client, sub = _id(), _id()
        conn.execute(text("INSERT INTO core_clients (id) VALUES (:c)"), {"c": client})
        conn.execute(text("INSERT INTO core_subscriptions (id, client_id, source, external_id) "
                          "VALUES (:s, :c, :src, :ext)"),
                     {"s": sub, "c": client, "src": source, "ext": f"sub-sintetico-{source}-{i}"})
        conn.execute(text("""INSERT INTO core_payments (id, subscription_id, source, external_id, source_status,
                occurred_at, amount, currency, rejection_code, rejection_reason) VALUES
            (:p, :s, :src, :ext, 'rechazado', :d, 9000, 'CLP', 'X1', :r)"""),
                     {"p": _id(), "s": sub, "src": source, "ext": f"pay-sintetico-{source}-{i}",
                      "d": NOW - timedelta(days=40), "r": reason.format(i=i)})


def test_common_reason_is_exported_normalized_and_rare_one_is_suppressed(conn) -> None:
    _seed(conn)
    # Común: 12 clientes distintos; cada glosa trae cifras y un correo propios que no deben salir.
    _seed_common_reason(conn, 12, "Pago RECHAZADO: Tarjeta  sin cupo, monto $1.990 el 09/12/2026 cliente{i}@ejemplo.cl")
    # Rara: 3 clientes con un nombre en la glosa.
    _seed_common_reason(conn, 3, "Rechazo pedido por Juanita Pérez Sintética", source="payku")
    _set_key(conn)
    rows = _rows(conn)
    common = [r for r in rows if r["reason_template"] is not None]
    assert len(common) == 12
    assert {r["reason_template"] for r in common} == {"pago rechazado: tarjeta sin cupo, monto $# el # <email>"}
    assert all(r["reason_suppressed"] is False for r in common)
    rare = [r for r in rows if r["channel"] == "payku" and r["evidence_origin"] == "payment"]
    assert len(rare) == 3 and all(r["reason_template"] is None and r["reason_suppressed"] for r in rare)
    # Lo del primer sembrado tiene menos de 10 clientes: oculto, con la marca puesta.
    toku_seed = [r for r in rows if r["channel"] == "tch"]
    assert all(r["reason_template"] is None and r["reason_suppressed"] is True for r in toku_seed)
    dump = repr(rows)
    for secret in ("Juanita", "ejemplo.cl", "1.990", "09/12", FAKE_RUT, "secreto", "sintetico"):
        assert secret not in dump
    assert not any(ch.isdigit() for r in common for ch in r["reason_template"])
    assert all(r["export_version"] == "ml-export-v2" for r in rows)
