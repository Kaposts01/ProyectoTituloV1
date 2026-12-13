"""PERF-DASH-02: cache del resumen general por version de datos."""

from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.db.session import engine
from app.services import dashboard_general, dashboard_general_cache, rejected_month
from app.services.dashboard_general_cache import (
    SUMMARY_TABLES,
    cached_general_summary,
    data_version,
)

NOW = datetime(2026, 10, 15, 12, 0, tzinfo=ZoneInfo("America/Santiago"))


@pytest.fixture
def cache_on(monkeypatch):
    monkeypatch.setattr(dashboard_general_cache, "ENABLED", True)
    monkeypatch.setattr(rejected_month, "now_chile", lambda: NOW)
    calls: list[tuple] = []

    def fake_build(db, month, channels):
        calls.append((month, tuple(channels)))
        return {"n": len(calls)}

    monkeypatch.setattr(dashboard_general_cache, "build_general_summary", fake_build)
    version = {"v": 1}
    monkeypatch.setattr(dashboard_general_cache, "data_version", lambda db: version["v"])
    return calls, version


def test_reuses_summary_while_data_does_not_change(cache_on):
    calls, _ = cache_on
    first = cached_general_summary(None, None, ["virtualpos", "toku"])
    assert cached_general_summary(None, None, ["virtualpos", "toku"]) is first
    assert len(calls) == 1


def test_recomputes_when_tables_change(cache_on):
    calls, version = cache_on
    cached_general_summary(None, None, ["toku"])
    version["v"] = 2
    assert cached_general_summary(None, None, ["toku"]) == {"n": 2}
    assert len(calls) == 2


def test_key_includes_month_channels_and_day(cache_on, monkeypatch):
    calls, _ = cache_on
    cached_general_summary(None, None, ["toku"])
    cached_general_summary(None, "2026-09", ["toku"])
    cached_general_summary(None, None, ["toku", "tch"])
    monkeypatch.setattr(rejected_month, "now_chile", lambda: NOW.replace(day=16))
    cached_general_summary(None, None, ["toku"])
    assert len(calls) == 4


def test_entry_expires(cache_on, monkeypatch):
    calls, _ = cache_on
    clock = {"t": 1000.0}
    monkeypatch.setattr(dashboard_general_cache.time, "monotonic", lambda: clock["t"])
    cached_general_summary(None, None, ["toku"])
    clock["t"] += dashboard_general_cache.MAX_AGE_SECONDS + 1
    cached_general_summary(None, None, ["toku"])
    assert len(calls) == 2


def test_warm_reports_only_real_recalculation(cache_on):
    calls, version = cache_on
    assert dashboard_general_cache.warm_general_summary(None) is True
    assert dashboard_general_cache.warm_general_summary(None) is False
    version["v"] = 3
    assert dashboard_general_cache.warm_general_summary(None) is True
    assert calls[-1] == (None, tuple(dashboard_general.CHANNELS))


def test_disabled_always_builds(monkeypatch):
    calls = []
    monkeypatch.setattr(dashboard_general_cache, "build_general_summary", lambda db, m, c: calls.append(1) or {})
    cached_general_summary(None, None, ["toku"])
    cached_general_summary(None, None, ["toku"])
    assert len(calls) == 2


def test_data_version_reads_postgres_counters():
    with Session(engine) as db:
        assert isinstance(data_version(db), int)


def test_summary_tables_cover_every_table_the_summary_reads(monkeypatch):
    """Si el resumen empieza a leer otra tabla, hay que sumarla a SUMMARY_TABLES (si no, el cache no la ve cambiar)."""
    monkeypatch.setattr(rejected_month, "now_chile", lambda: NOW)
    seen: set[str] = set()

    def capture(conn, cursor, statement, params, context, executemany):
        seen.update(re.findall(r'\b(?:FROM|JOIN)\s+"?([a-z_][a-z0-9_]*)"?', statement, flags=re.IGNORECASE))

    event.listen(engine, "before_cursor_execute", capture)
    try:
        with Session(engine) as db:
            dashboard_general.build_general_summary(db, None, list(dashboard_general.CHANNELS))
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    tables = {name for name in seen if not name.startswith(("anon_", "pg_"))} - {"unnest", "generate_series"}
    assert tables, "no se capturo ninguna consulta"
    assert tables <= set(SUMMARY_TABLES), f"tablas sin version: {sorted(tables - set(SUMMARY_TABLES))}"
