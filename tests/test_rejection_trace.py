"""Synthetic provenance contracts; no DB, APIs, training or private report files."""

import subprocess
import sys
from dataclasses import FrozenInstanceError, asdict

import pytest

from app.services.rejection_trace import (
    catalogue_entries,
    lookup_entry,
    trace_rejection,
)


@pytest.mark.parametrize("source", ["virtualpos", "virtualpos1", "virtualpos2", "toku", "payku", "tch"])
def test_every_catalogue_has_scoped_versioned_references(source):
    entries = catalogue_entries(source)
    assert len({(e.namespace, e.key) for e in entries}) == len(entries)
    for entry in entries:
        assert entry.label and entry.version and entry.reference.location and entry.reference.reviewed_on
        assert entry.reference.kind in {"public_documentation", "historical_report", "documented_example", "internal_mapping"}
        assert entry.label_kind == "internal_paraphrase"


def test_vp_contract_and_acquirer_example_have_different_evidence_levels():
    assert lookup_entry("virtualpos1", "-8").reference.kind == "public_documentation"
    assert lookup_entry("virtualpos2", "-2122").reference.kind == "documented_example"
    assert lookup_entry("virtualpos1", "-2119") is None
    assert lookup_entry("payku", "-8") is None
    assert lookup_entry("tch", "-8") is None


def test_raw_glosa_and_code_are_distinct_from_catalogue_label_and_do_not_leak_in_repr():
    r = trace_rejection("virtualpos2", code=" -8 ", reason="SYNTHETIC_PRIVATE_MESSAGE", origin="api", code_origin="provider")
    assert r.original_code == " -8 " and r.original_reason == "SYNTHETIC_PRIVATE_MESSAGE"
    assert r.entry.key == "-8" and r.matched_by == "provider_code"
    assert r.entry.label != r.original_reason and r.source == "virtualpos2"
    assert "SYNTHETIC_PRIVATE_MESSAGE" not in repr(r)
    assert r.contract.kind == "public_documentation"
    with pytest.raises(FrozenInstanceError):
        r.source = "toku"


@pytest.mark.parametrize("detail", ["1051", "2043", "2044"])
def test_toku_public_supplement_has_current_reference_and_preserves_severity(detail):
    entry = lookup_entry("toku", "PEPSP"+detail)
    assert entry.reference.kind == "public_documentation" and entry.severity == "PE"
    result = trace_rejection("toku", code="TEPSP"+detail, origin="api", code_origin="provider")
    assert result.reported_severity == "TE" and "severity_conflict" in result.review_reasons
    assert result.review_required


def test_toku_historical_catalogue_is_not_misrepresented_as_current_public_catalogue():
    assert lookup_entry("toku", "TEPSP1001").reference.kind == "historical_report"
    assert len(catalogue_entries("toku")) == 27
    r = trace_rejection("toku", code="TEPSP1001", reason="[51] REINTENTAR EL 01-01-2026 A LAS 07:33", origin="api", code_origin="provider")
    assert r.original_reason.endswith("07:33") and r.processor_code == "51"
    assert r.normalized_reason == "REINTENTAR"
    assert r.entry.key == "1001" and r.reported_severity == "TE"
    assert r.normalization_reference.endswith("normalize_processor_message")


def test_payku_numeric_gateway_response_keeps_unknown_cause():
    r = trace_rejection("payku", reason="-11 ", origin="api", code_origin="provider")
    assert r.original_reason == "-11 " and r.normalized_code == "-11"
    assert r.entry is None and r.matched_by == "none" and r.review_required
    assert "undocumented_numeric_code" in r.review_reasons
    assert r.observation_reference.kind == "historical_observation"


def test_payku_message_group_is_an_internal_key_not_a_provider_code():
    r = trace_rejection("payku", reason="Excede cupo máximo mensual.", origin="api", code_origin="unknown")
    assert r.entry.namespace == "internal_message" and r.entry.key == "MONTHLY_LIMIT"
    assert r.entry.reference.kind == "public_documentation" and r.matched_by == "documented_message"
    assert r.normalized_code is None
    assert lookup_entry("payku", "MONTHLY_LIMIT") is None


def test_subscription_fallback_is_not_applied_to_every_payku_payment():
    payment = trace_rejection("payku", reason="maximum attempt limit", origin="api", code_origin="unknown")
    subscription = trace_rejection("payku", reason="maximum attempt limit", origin="api", code_origin="unknown", resource="subscription")
    assert payment.entry is None
    assert subscription.entry.namespace == "subscription_status"
    assert subscription.entry.reference.kind == "internal_mapping"
    assert "subscription_status_not_attempt_reason" in subscription.review_reasons
    assert subscription.review_required


@pytest.mark.parametrize("origin_kind", ["unknown", "derived", "provider"])
def test_tch_does_not_invent_an_official_catalogue_from_report_slugs(origin_kind):
    r = trace_rejection("tch", code="FONDOS_INSUFICIENTES", reason="Fondos insuficientes", origin="report", code_origin=origin_kind)
    assert catalogue_entries("tch") == () and r.entry is None
    assert r.code_origin == origin_kind and r.normalized_code == "FONDOS_INSUFICIENTES"
    assert r.contract.kind == "local_layout" and r.review_required
    assert "bank_catalogue_unverified" in r.review_reasons


def test_derived_or_ambiguous_codes_do_not_gain_provider_authority():
    for kind in ("derived", "unknown"):
        r = trace_rejection("virtualpos1", code="-8", origin="report", code_origin=kind)
        assert r.entry is None and r.review_required
        assert "code_origin_"+kind in r.review_reasons


def test_unknown_and_missing_evidence_stay_explicit():
    r = trace_rejection("toku", code="TEPSP8888", origin="api", code_origin="provider")
    assert r.entry is None and r.reported_severity == "TE" and r.review_required
    assert "unknown_code" in r.review_reasons
    assert "missing_evidence" in trace_rejection("tch", origin="report", code_origin="unknown").review_reasons
    assert not {"probability", "confidence", "recommended_action"} & asdict(r).keys()


@pytest.mark.parametrize("kwargs", [{"source": "virtualpos-attacker"}, {"source": "tch", "origin": "unknown"}, {"source": "payku", "resource": "client"}, {"source": "tch", "code_origin": "official"}, {"source": "toku", "reason": {}}, {"source": "tch", "code": "SECRET"*30}])
def test_invalid_contracts_fail_without_echoing_input(kwargs):
    args = {"source": "toku", "origin": "api", "code_origin": "provider"} | kwargs
    with pytest.raises((ValueError, TypeError)) as error:
        trace_rejection(**args)
    assert "SECRET" not in str(error.value)


def test_import_has_no_runtime_network_database_or_learning_side_effects():
    code = "import sys; from app.services.rejection_trace import trace_rejection; trace_rejection('tch',origin='report',code_origin='unknown'); assert not {'app.main','app.core.config','app.db.session','sqlalchemy','httpx','sklearn','pandas'} & set(sys.modules)"
    subprocess.run([sys.executable, "-c", code],check=True,capture_output=True,timeout=20)


def test_long_glosas_are_preserved_and_partial_normalization_is_marked():
    reason = "SYNTHETIC "*30
    r = trace_rejection("toku", reason=reason, origin="api", code_origin="unknown")
    assert r.original_reason == reason and len(r.normalized_reason) <= 200
    assert "normalization_may_be_partial" in r.review_reasons and r.review_required


@pytest.mark.parametrize("source", ["virtualpos1", "toku"])
def test_new_catalogue_entry_without_provenance_cannot_be_claimed_official(source, monkeypatch):
    from app.services import rejection_trace as module
    from app.services.toku_rejection_codes import TokuRejectionCode

    if source == "toku":
        monkeypatch.setitem(module.TOKU_REJECTION_CODES, "8888", TokuRejectionCode("8888", "TE", "Synthetic", "Synthetic"))
        code = "TEPSP8888"
    else:
        monkeypatch.setitem(module.VP_REJECTION_LABELS, "-9999", "Synthetic")
        code = "-9999"
    r = trace_rejection(source, code=code, origin="api", code_origin="provider")
    assert r.entry.reference.kind == "internal_mapping"
    assert r.review_required and "catalogue_provenance_pending" in r.review_reasons


def test_success_is_not_silently_treated_as_a_rejection():
    r = trace_rejection("toku", code="SUTOK0000", origin="api", code_origin="provider")
    assert r.entry.severity == "SU"
    assert "success_code_not_rejection" in r.review_reasons and r.review_required


def test_iso_only_glosa_is_preserved_as_unmapped_processor_evidence():
    r = trace_rejection("toku", reason="[51]", origin="api", code_origin="unknown")
    assert r.processor_code == "51" and r.original_reason == "[51]" and r.entry is None
    assert "missing_evidence" not in r.review_reasons
    assert "unmapped_evidence" in r.review_reasons


def test_tch_origin_cannot_claim_a_nonexistent_api_contract():
    with pytest.raises(ValueError):
        trace_rejection("tch", origin="api", code_origin="provider")


@pytest.mark.parametrize("origin", ["report", "legacy"])
def test_declared_capture_does_not_gain_api_provenance_from_a_known_code(origin):
    r = trace_rejection("virtualpos1", code="-8", origin=origin, code_origin="provider")
    assert r.entry.reference.kind == "public_documentation"
    assert r.contract.kind == "caller_declared" and r.review_required


@pytest.mark.parametrize("detail", ["1051", "2043", "2044"])
def test_shared_formatter_can_use_new_glosas_without_importing_trace_or_ml(detail):
    from app.services.rejection_format import format_rejection_reason, rejection_text
    from app.services.toku_rejection_codes import lookup_toku_code

    label = lookup_toku_code(detail).message
    assert format_rejection_reason("toku", "PEPSP"+detail, None) == label
    assert label in rejection_text("toku", "PEPSP"+detail)


def test_updated_descriptions_do_not_add_unproved_stolen_or_unsupported_claims():
    from app.services.toku_rejection_codes import lookup_toku_code

    assert "robada" not in lookup_toku_code("1011").description.casefold()
    assert lookup_toku_code("2035").description.startswith("Rechazo informado sin acreditar")
