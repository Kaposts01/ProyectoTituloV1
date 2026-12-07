"""Explicit future-only read adapter. No connection is opened by importing this module."""

import re
from urllib.parse import unquote, urlsplit

from app.ml.extraction import candidate_rows, instant, queries


def check_connection_url(value, expected_database):
    uri = urlsplit(value)
    if (uri.scheme not in {"postgres", "postgresql"} or uri.hostname not in {"127.0.0.1", "localhost", "::1"}
            or uri.port != 5433 or uri.query or uri.fragment or not uri.username
            or not re.fullmatch(r"crm_(?:qa|ml_copy)_[a-z0-9_]{1,48}", expected_database)
            or unquote(uri.path) != "/"+expected_database):
        raise ValueError("Solo copia local autorizada y rol de lectura; no base operativa")


def collect(task, *, connection_url, expected_database, sources, as_of, maximum, connector=None):
    check_connection_url(connection_url, expected_database)
    queries(task)
    instant(as_of)
    # Validate the entire scope before even constructing a connection.
    candidate_rows(task, [], sources=sources, as_of=as_of, maximum=maximum)
    if connector is None:
        import psycopg
        from psycopg.rows import dict_row

        def connector(url, **kw):
            return psycopg.connect(url, row_factory=dict_row, **kw)
    conn = connector(connection_url, autocommit=True, connect_timeout=10,
                     options="-c default_transaction_read_only=on -c statement_timeout=30000 -c lock_timeout=2000 -c search_path=pg_catalog,public")
    records = []
    try:
        conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        state = conn.execute("SELECT current_database() AS db, current_setting('transaction_read_only') AS ro, current_setting('transaction_isolation') AS isolation").fetchone()
        if state != {"db": expected_database, "ro": "on", "isolation": "repeatable read"}:
            raise ValueError("Destino o transaccion no corresponden")
        role = conn.execute("SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls FROM pg_roles WHERE rolname=current_user").fetchone()
        if role is None or any(role.values()):
            raise ValueError("Rol privilegiado no permitido")
        tables = ["public.payment_rejection_details"] if task == "p1" else ["public.payment_rejection_details", "public.core_charges", "public.core_payments"]
        for table in tables:
            permissions = conn.execute("SELECT has_table_privilege(current_user,%s,'SELECT') AS readable, has_table_privilege(current_user,%s,'INSERT,UPDATE,DELETE,TRUNCATE') AS writable", (table, table)).fetchone()
            if permissions != {"readable": True, "writable": False}:
                raise ValueError("Se requiere rol dedicado sin permisos de escritura")
        for query in queries(task):
            rows = conn.execute(query, {"sources": sorted(sources), "as_of": instant(as_of), "limit": maximum+1}).fetchmany(maximum+1)
            records.extend(rows)
            if len(records) > maximum:
                raise ValueError("Limite excedido; revisa alcance antes de extraer")
        return candidate_rows(task, records, sources=sources, as_of=as_of, maximum=maximum)
    finally:
        try:
            conn.execute("ROLLBACK")
        finally:
            conn.close()
