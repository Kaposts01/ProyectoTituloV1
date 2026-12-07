"""Synthetic projections and fake connections only; no database is opened."""

import subprocess
import sys

import pytest
from test_ml_evaluation import snapshot

from app.ml.export_snapshot import prepare_snapshot
from app.ml.extraction import (
    candidate_rows,
    fingerprint,
    queries,
    review_template,
    reviewed_snapshot,
)
from app.ml.extraction_db import check_connection_url, collect

URL = "postgresql://readonly:synthetic@127.0.0.1:5433/crm_qa_socio"


def fixture(task="p2"):
    document = snapshot(task)
    records = []
    if task == "p1":
        for obs in document["observations"]:
            records.append({"row_id": obs["observation_id"], "source": obs["context"]["source"],
                            "resource_type": obs["context"]["resource_type"], "code": obs["context"]["code"],
                            "reason_sha256": "c"*64, "occurred_at": obs["occurred_at"], "available_at": obs["available_at"]})
    else:
        for event in document["events"]:
            records.append({"row_id": event["event_id"], "source": event["source"], "candidate_kind": "rejection_candidate",
                            **{name: event[name] for name in ("obligation_id", "subscription_id", "amount", "currency", "occurred_at", "available_at")}})
    rows = candidate_rows(task, records, sources=[records[0]["source"]], as_of=document["as_of"], maximum=100)
    candidate = {"version": "reviewed-extraction-v1", "task": task, "candidate_id": "d"*64,
                 "as_of": document["as_of"], "rows": rows, "query_sha256": fingerprint(queries(task))}
    review = review_template(candidate)
    review.update(privacy_reviewed=True, policy_reviewed=True, review_history_complete=True,
                  reviews=document.get("reviews", []), coverages=document.get("coverages", []))
    contexts = {o["observation_id"]: o["context"] for o in document.get("observations", [])}
    for decision in review["decisions"]:
        decision.update(include=True, exclusion_reason=None, evidence_verified=True,
                        context=contexts.get(decision["row_id"]), kind=None if task == "p1" else "rejection")
    return candidate, review


@pytest.mark.parametrize("task", ["p1", "p2"])
def test_reviewed_projection_produces_valid_snapshot_without_inventing_labels(task):
    candidate, review = fixture(task)
    data, accounting = reviewed_snapshot(candidate, review, code_revision="a"*40, dependencies_sha256="b"*64)
    result = prepare_snapshot(data, allow_reviewed_real=True)
    assert len(result.dataset.rows) == 4
    assert accounting["dataset_rows"] == 4


def test_template_is_never_approved_by_default():
    candidate, _ = fixture()
    with pytest.raises(ValueError):
        reviewed_snapshot(candidate, review_template(candidate), code_revision="a"*40, dependencies_sha256="b"*64)


@pytest.mark.parametrize("case", ["missing", "fingerprint", "unverified", "wrong-source", "auto-label"])
def test_review_cannot_silently_select_or_relabel_different_evidence(case):
    candidate, review = fixture("p1")
    if case == "missing":
        review["decisions"].pop()
    elif case == "fingerprint":
        review["decisions"][0]["row_sha256"] = "0"*64
    elif case == "unverified":
        review["decisions"][0]["evidence_verified"] = False
    elif case == "auto-label":
        review["decisions"][0]["kind"] = "FUNDS"
    else:
        review["decisions"][0]["context"]["source"] = "payku"
    with pytest.raises(ValueError):
        reviewed_snapshot(candidate, review, code_revision="a"*40, dependencies_sha256="b"*64)


def test_missing_coverage_never_becomes_negative_outcomes():
    candidate, review = fixture()
    review["coverages"] = []
    with pytest.raises(ValueError, match="Sin filas aptas"):
        reviewed_snapshot(candidate, review, code_revision="a"*40, dependencies_sha256="b"*64)


def test_p1_reviewer_cannot_approve_their_own_label():
    candidate, review = fixture("p1")
    for row in review["reviews"]:
        row["actor_id"] = "00000000-0000-0000-0000-000000000001"
    with pytest.raises(ValueError):
        reviewed_snapshot(candidate, review, code_revision="a"*40, dependencies_sha256="b"*64)


def test_unexpected_personal_columns_fail_closed():
    candidate, _ = fixture("p1")
    row = {k: v for k, v in candidate["rows"][0].items() if k != "row_sha256"}
    row["reason"] = "Never retain this unreviewed field"
    with pytest.raises(ValueError):
        candidate_rows("p1", [row], sources=["toku"], as_of=candidate["as_of"], maximum=100)


@pytest.mark.parametrize("url,name", [(URL.replace('crm_qa_socio','crm'), 'crm'),
                                    (URL.replace('127.0.0.1','remote.example'), 'crm_qa_socio'),
                                    (URL+'?options=write', 'crm_qa_socio'), (URL, 'crm_qa_other')])
def test_original_remote_or_mismatched_database_rejected(url, name):
    with pytest.raises(ValueError):
        check_connection_url(url, name)


class FakeResult:
    def __init__(self, value):
        self.value = value

    def fetchone(self):
        return self.value

    def fetchmany(self, n):
        return self.value[:n]


class FakeConnection:
    def __init__(self, rows, *, writable=False, privileged=False, fail=False):
        self.rows, self.writable, self.privileged, self.fail = rows, writable, privileged, fail
        self.statements = []
        self.closed = False

    def execute(self, sql, params=None):
        self.statements.append(sql)
        if sql.startswith("SELECT current_database"):
            return FakeResult({"db": "crm_qa_socio", "ro": "on", "isolation": "repeatable read"})
        if sql.startswith("SELECT rolsuper"):
            return FakeResult({"rolsuper": self.privileged, "rolcreatedb": False})
        if sql.startswith("SELECT has_table"):
            return FakeResult({"readable": True, "writable": self.writable})
        if sql in queries("p1"):
            if self.fail:
                raise ValueError("private failure never logged")
            return FakeResult(self.rows)
        return FakeResult(None)

    def close(self):
        self.closed = True


@pytest.mark.parametrize("failure", [None, "write-role", "superuser", "query", "limit"])
def test_readonly_repeatable_transaction_always_rolls_back(failure):
    candidate, _ = fixture("p1")
    rows = [{k: v for k, v in row.items() if k != "row_sha256"} for row in candidate["rows"]]
    conn = FakeConnection(rows, writable=failure == "write-role", privileged=failure == "superuser", fail=failure == "query")

    def connector(url, **kwargs):
        assert kwargs["autocommit"] is True and "default_transaction_read_only=on" in kwargs["options"]
        return conn

    def run():
        return collect("p1", connection_url=URL, expected_database="crm_qa_socio", sources=["toku"],
                       as_of=candidate["as_of"], maximum=1 if failure == "limit" else 100, connector=connector)

    if failure:
        with pytest.raises(ValueError):
            run()
    else:
        assert len(run()) == 4
    assert conn.statements[0] == "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY"
    assert conn.statements[-1] == "ROLLBACK" and conn.closed
    assert not any(s.startswith(("INSERT", "UPDATE", "DELETE", "CREATE", "COMMIT")) for s in conn.statements)


def test_bad_target_fails_before_connector_is_called():
    def connector(*a, **kw):
        pytest.fail("No connection permitted")
    with pytest.raises(ValueError):
        collect("p1", connection_url=URL, expected_database="crm", sources=["toku"],
                as_of="2026-01-01T00:00:00Z", maximum=10, connector=connector)


def test_show_sql_never_imports_driver_or_app_runtime():
    script = "import sys; from scripts.ml.extract_snapshot import main; assert not {'psycopg','sqlalchemy','app.main','sklearn'} & set(sys.modules); main(['show-sql','--task','p1'])"
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, timeout=20)
    assert result.returncode == 0
    assert b"r.reason AS" not in result.stdout and b"sha256" in result.stdout


def test_cli_collect_requires_flag_before_touching_files_or_connecting():
    from scripts.ml.extract_snapshot import main

    assert main(["collect", "--task", "p1", "--source", "toku", "--as-of", "2026-01-01T00:00:00Z",
                 "--expected-database", "crm_qa_socio", "--approval-reference", "absent.txt", "--destination", "out.json"]) == 2
