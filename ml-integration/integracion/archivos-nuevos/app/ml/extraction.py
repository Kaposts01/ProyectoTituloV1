"""Reviewable projections -> reviewed ML-04 snapshots. No DB imports or model fitting."""

import hashlib
import re
from datetime import UTC, datetime
from uuid import UUID

from app.ml.annotation_contract import AnnotationContext
from app.ml.dataset_export import canonical_json
from app.ml.export_snapshot import INPUT_VERSION, exact, prepare_snapshot
from app.ml.temporal_dataset import SOURCES

VERSION = "reviewed-extraction-v1"
CODE = "CASE WHEN r.code ~ '^(-?[0-9]{1,6}|[A-Z][A-Z0-9_-]{0,31})?$' THEN r.code ELSE NULL END"
P1_SQL = f"""SELECT r.id::text AS row_id, r.source,
 CASE WHEN r.charge_external_id IS NOT NULL THEN 'charge' ELSE 'payment' END AS resource_type,
 {CODE} AS code, encode(sha256(convert_to(coalesce(r.reason,''),'UTF8')),'hex') AS reason_sha256,
 r.rejected_at AS occurred_at, greatest(r.captured_at,r.checked_at) AS available_at
 FROM public.payment_rejection_details r
 WHERE r.source = ANY(%(sources)s) AND greatest(r.captured_at,r.checked_at) <= %(as_of)s
 ORDER BY r.id LIMIT %(limit)s"""
REJECTIONS_SQL = """SELECT r.id::text AS row_id, r.source, 'rejection_candidate'::text AS candidate_kind,
 c.id::text AS obligation_id, c.subscription_id::text AS subscription_id,
 r.amount::text AS amount, c.currency, r.rejected_at AS occurred_at,
 greatest(r.captured_at,r.checked_at,c.updated_at) AS available_at
 FROM public.payment_rejection_details r
 JOIN public.core_charges c ON c.source=r.source AND c.external_id=r.charge_external_id
 WHERE r.source = ANY(%(sources)s) AND greatest(r.captured_at,r.checked_at,c.updated_at) <= %(as_of)s
 ORDER BY r.id LIMIT %(limit)s"""
PAYMENTS_SQL = """SELECT p.id::text AS row_id, p.source, 'payment_candidate'::text AS candidate_kind,
 c.id::text AS obligation_id, c.subscription_id::text AS subscription_id,
 p.amount::text AS amount, p.currency, p.occurred_at,
 greatest(p.created_at,p.updated_at,c.updated_at) AS available_at
 FROM public.core_payments p JOIN public.core_charges c ON c.id=p.charge_id AND c.source=p.source
 WHERE p.source = ANY(%(sources)s) AND greatest(p.created_at,p.updated_at,c.updated_at) <= %(as_of)s
 ORDER BY p.id LIMIT %(limit)s"""


def queries(task):
    if task not in {"p1", "p2"}:
        raise ValueError("Tarea invalida")
    return (P1_SQL,) if task == "p1" else (REJECTIONS_SQL, PAYMENTS_SQL)


def fingerprint(value):
    return hashlib.sha256(canonical_json(value)).hexdigest()


def instant(value):
    result = datetime.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(result, datetime) or result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("Reloj con zona requerido")
    return result.astimezone(UTC)


def candidate_rows(task, records, *, sources, as_of, maximum):
    """Reject unexpected columns/types; never accepts raw reason, payload or external person IDs."""
    queries(task)
    instant(as_of)
    if not sources or set(sources)-SOURCES or type(maximum) is not int or not 1 <= maximum <= 100_000:
        raise ValueError("Alcance invalido")
    if len(records) > maximum:
        raise ValueError("Limite excedido; no truncar silenciosamente")
    common = {"row_id", "source", "occurred_at", "available_at"}
    fields = common | ({"resource_type", "code", "reason_sha256"} if task == "p1"
                       else {"candidate_kind", "obligation_id", "subscription_id", "amount", "currency"})
    seen, result = set(), []
    for raw in records:
        row = dict(exact(raw, fields))
        UUID(row["row_id"])
        if row["source"] not in sources or row["row_id"] in seen:
            raise ValueError("Candidato duplicado o fuera del alcance")
        seen.add(row["row_id"])
        for name in ("occurred_at", "available_at"):
            if row[name] is not None:
                clock = instant(row[name])
                if clock > instant(as_of):
                    raise ValueError("Dato posterior al corte")
                row[name] = clock.isoformat()
        if row["available_at"] is None:
            raise ValueError("Disponibilidad no verificable")
        if task == "p1":
            if row["resource_type"] not in {"charge", "payment"}:
                raise ValueError("Recurso invalido")
            if not isinstance(row["reason_sha256"], str) or not re.fullmatch(r"[a-f0-9]{64}", row["reason_sha256"]):
                raise ValueError("Fingerprint de glosa invalido")
            if row["code"] is not None and (not isinstance(row["code"], str)
                                             or not re.fullmatch(r"(?:-?[0-9]{1,6}|[A-Z][A-Z0-9_-]{0,31})?", row["code"])):
                raise ValueError("Codigo requiere revision; no retener texto libre")
        else:
            UUID(row["obligation_id"])
            if row["subscription_id"] is not None:
                UUID(row["subscription_id"])
            if row["candidate_kind"] not in {"rejection_candidate", "payment_candidate"}:
                raise ValueError("Tipo de candidato invalido")
            if row["amount"] is not None and (type(row["amount"]) is not str or len(row["amount"]) > 32):
                raise ValueError("Monto invalido")
            if row["currency"] not in {None, "CLP"}:
                raise ValueError("Moneda fuera del estudio")
        result.append(row | {"row_sha256": fingerprint(row)})
    return sorted(result, key=lambda r: r["row_id"])


def review_template(candidate):
    """Unapproved by default. No category or reconciliation is inferred from the CRM."""
    return {"version": VERSION, "task": candidate["task"], "candidate_id": candidate["candidate_id"],
            "privacy_reviewed": False, "policy_reviewed": False, "study_mode": "retrospective-limited",
            "review_history_complete": False, "decisions": [
                {"row_id": row["row_id"], "row_sha256": row["row_sha256"], "include": False,
                 "exclusion_reason": "review_required", "evidence_verified": False,
                 "context": None, "kind": None} for row in candidate["rows"]],
            "reviews": [], "coverages": []}


def reviewed_snapshot(candidate, review, *, code_revision, dependencies_sha256):
    exact(review, {"version", "task", "candidate_id", "privacy_reviewed", "policy_reviewed", "study_mode",
                   "review_history_complete", "decisions", "reviews", "coverages"})
    if (review["version"] != VERSION or review["candidate_id"] != candidate["candidate_id"]
            or review["task"] != candidate["task"] or review["privacy_reviewed"] is not True
            or review["policy_reviewed"] is not True or review["study_mode"] != "retrospective-limited"):
        raise ValueError("Revision explicita del mismo corte requerida")
    if type(review["decisions"]) is not list or len(review["decisions"]) != len(candidate["rows"]):
        raise ValueError("Cada candidato debe quedar contabilizado")
    rows = {row["row_id"]: row for row in candidate["rows"]}
    seen, observations, events, excluded = set(), [], [], {}
    for decision in review["decisions"]:
        exact(decision, {"row_id", "row_sha256", "include", "exclusion_reason", "evidence_verified", "context", "kind"})
        row = rows.get(decision["row_id"])
        if row is None or row["row_id"] in seen or row["row_sha256"] != decision["row_sha256"]:
            raise ValueError("Revision no corresponde al candidato")
        seen.add(row["row_id"])
        if type(decision["include"]) is not bool:
            raise ValueError("Decision invalida")
        if not decision["include"]:
            reason = decision["exclusion_reason"]
            if reason not in {"privacy", "missing_clock", "unverified_link", "unverified_history", "no_label", "not_eligible"}:
                raise ValueError("Resolver cada revision pendiente")
            excluded[reason] = excluded.get(reason, 0)+1
            continue
        if decision["evidence_verified"] is not True or decision["exclusion_reason"] is not None or row["occurred_at"] is None:
            raise ValueError("Evidencia verificada requerida")
        if candidate["task"] == "p1":
            context = AnnotationContext(**decision["context"])
            if (context.source, context.resource_type, context.code) != (row["source"], row["resource_type"], row["code"]):
                raise ValueError("Contexto no corresponde al registro")
            if decision["kind"] is not None:
                raise ValueError("P1 no recibe clase inferida por estado")
            observations.append({"observation_id": row["row_id"], "context": decision["context"],
                                 "occurred_at": row["occurred_at"], "available_at": row["available_at"]})
        else:
            kind = decision["kind"]
            if (decision["context"] is not None or kind not in {"rejection", "confirmed_full_payment", "partial_payment", "reversal", "ambiguous"}
                    or ((kind == "rejection") != (row["candidate_kind"] == "rejection_candidate"))):
                raise ValueError("Clasificacion de evento incompatible")
            events.append({"event_id": row["row_id"], "source": row["source"], "obligation_id": row["obligation_id"],
                           "subscription_id": row["subscription_id"], "kind": kind, "occurred_at": row["occurred_at"],
                           "available_at": row["available_at"], "amount": row["amount"], "currency": row["currency"],
                           "link_verified": True, "due_at": None, "due_available_at": None})
    if candidate["task"] == "p1" and review["coverages"]:
        raise ValueError("Cobertura P2 no corresponde a P1")
    if candidate["task"] == "p2" and review["reviews"]:
        raise ValueError("Revisiones P1 no corresponden a P2")
    obligations = {(row["source"], row["obligation_id"]) for row in events}
    if any((p["source"], p["obligation_id"]) not in obligations for p in review["coverages"]):
        raise ValueError("Cobertura ajena a las obligaciones incluidas")
    document = {"schema_version": INPUT_VERSION, "task": candidate["task"], "purpose": "reviewed-real",
                "as_of": candidate["as_of"], "privacy_reviewed": True, "policy_reviewed": True,
                "provenance": {"adapter_version": "reviewed-sql-v1", "query_sha256": candidate["query_sha256"],
                               "source_snapshot_sha256": fingerprint(candidate), "code_revision": code_revision,
                               "dependencies_sha256": dependencies_sha256, "study_mode": review["study_mode"]}}
    if candidate["task"] == "p1":
        document.update(observations=observations, reviews=review["reviews"], review_history_complete=review["review_history_complete"])
    else:
        document.update(events=events, coverages=review["coverages"])
    data = canonical_json(document)
    prepared = prepare_snapshot(data, allow_reviewed_real=True)
    if not prepared.dataset.rows:
        raise ValueError("Sin filas aptas: no completar faltantes ni falsear relojes")
    return data, {"excluded": excluded, "included_candidates": len(observations)+len(events),
                  "dataset_rows": len(prepared.dataset.rows), "dataset_exclusions": dict(prepared.dataset.exclusions),
                  "review_sha256": fingerprint(review), "candidate_id": candidate["candidate_id"]}
