"""Pure, versioned provenance of rejection evidence, independent of ML taxonomy.

Inputs must already be sanitized by the caller. Original fields remain restricted:
this object is neither an anonymizer nor an API response. No IO, storage or action.
"""

import re
from dataclasses import dataclass, field

from app.services.payku_rejection_codes import (
    PAYKU_CATEGORY_LABELS,
    PAYKU_SUBSCRIPTION_REJECTION_LABELS,
    payku_rejection_category,
    payku_subscription_rejection_status,
)
from app.services.toku_rejection_codes import (
    TOKU_PUBLIC_SUPPLEMENT_CODES,
    TOKU_REJECTION_CODES,
    normalize_processor_message,
    parse_toku_response_code,
)
from app.services.vp_rejection_codes import VP_REJECTION_LABELS

VERSION = "rejection-provenance-v1"
REVIEWED_ON = "2026-12-07"
_SOURCES = {"virtualpos", "virtualpos1", "virtualpos2", "toku", "payku", "tch"}


@dataclass(frozen=True, slots=True)
class Reference:
    name: str
    location: str
    kind: str
    scope: str
    reviewed_on: str = REVIEWED_ON


_VP = Reference("VirtualPOS rejection object", "https://virtualpos.readme.io/reference/objeto-rechazo", "public_documentation", "Published rejection codes; normalized display labels are project paraphrases")
_VP_EXAMPLE = Reference("VP acquirer example", "docs/integrations/virtualpos/resources/payments.md", "documented_example", "Only -2122 in the recorded Klap example; not a complete acquirer catalogue")
_TOKU_API = Reference("Toku Transaction", "https://docs.trytoku.com/reference/transaction-object", "public_documentation", "Response code format and original processor message")
_TOKU_REPORT = Reference("Historical Toku report sheet", "docs/integrations/toku/resources/errors.md", "historical_report", "24 entries attributed by the existing module to the historical report sheet; private sheet not reread here")
_TOKU_PUBLIC = Reference("Toku public rejection codes", "https://docs.trytoku.com/reference/codigos-de-pago-rechazado", "public_documentation", "Explicit supplement 1051/2043/2044 only; not exhaustive across countries/products")
_PAYKU = Reference("Payku Transaction", "https://docs.payku.com/cl/api/transaction/", "public_documentation", "gateway_response.status/message; seven documented rejection messages")
_PAYKU_OBSERVATION = Reference("Recorded Payku numeric responses", "docs/integrations/payku/resources/rejection-reasons.md", "historical_observation", "Numeric messages recorded by the project on 2026-11-13; no homologated numeric dictionary or new account reads")
_PAYKU_STATUS = Reference("Payku subscription status fallback", "docs/integrations/payku/resources/statuses.md", "internal_mapping", "Project grouping of subscription last_status_current_payment; not an attempt cause")
_TCH = Reference("TCH report layout", "scripts/etl_tch.py", "local_layout", "Excel motive/optional explicit code; derived slugs are not official bank codes")
_REPORT_INPUT = Reference("Declared report evidence", "docs/integrations/rejection-provenance.md", "caller_declared", "Caller declares a report origin; this pure function does not open or authenticate a file")
_LEGACY_INPUT = Reference("Ambiguous legacy evidence", "docs/integrations/rejection-provenance.md", "caller_declared", "Original capture cannot be reconstructed from this function")
_PAYKU_DOCUMENTED_KEYS = frozenset({"REJECT", "RETRY", "ERROR", "RATE", "MONTHLY_LIMIT", "DAILY_LIMIT", "MCC"})
_UNREVIEWED = Reference("Unreviewed catalogue entry", "app/services/rejection_trace.py", "internal_mapping", "Entry added without an explicit reviewed provenance; do not treat it as official")
_VP_PUBLIC_CODES = frozenset({"-1", "-2", "-3", "-4", "-5", "-6", "-7", "-8", "-9", "-10", "-11", "-1001", "-1002", "-1003", "-1004", "-1005", "-1006", "-1007", "-1009", "-1010", "-1011", "-1013", "-1014", "-1015", "-1016", "-1017", "-1018"})
_TOKU_REPORT_CODES = frozenset({"0000", "1001", "1002", "1007", "1008", "1010", "1011", "1017", "1019", "1059", "1062", "1073", "2005", "2006", "2008", "2009", "2028", "2035", "2063", "2070", "2106", "4007", "5408", "9999"})
_DERIVED = Reference("TCH derived reason identifier", "scripts/etl_tch.py", "internal_mapping", "_code_from_reason normalizes a motive when no explicit code is present; this function does not generate it")


@dataclass(frozen=True, slots=True)
class CatalogueEntry:
    provider: str
    namespace: str
    key: str
    label: str
    reference: Reference
    severity: str | None = None
    label_kind: str = "internal_paraphrase"
    version: str = VERSION


def _provider(source):
    if not isinstance(source, str):
        raise TypeError("Fuente invalida")
    source = source.strip().casefold()
    if source not in _SOURCES:
        raise ValueError("Fuente no admitida")
    return source, "virtualpos" if source.startswith("virtualpos") else source


def catalogue_entries(source: str) -> tuple[CatalogueEntry, ...]:
    """Explicitly scoped catalogue; TCH has no verified bank dictionary here."""
    _, provider = _provider(source)
    if provider == "virtualpos":
        return tuple(CatalogueEntry(provider, "provider_code", code,
            "Limite de rechazos de la marca" if code == "-11" else label,
            _VP_EXAMPLE if code == "-2122" else (_VP if code in _VP_PUBLIC_CODES else _UNREVIEWED)) for code, label in VP_REJECTION_LABELS.items())
    if provider == "toku":
        return tuple(CatalogueEntry(provider, "provider_code", code, entry.message,
            _TOKU_PUBLIC if code in TOKU_PUBLIC_SUPPLEMENT_CODES else (_TOKU_REPORT if code in _TOKU_REPORT_CODES else _UNREVIEWED),
            severity=entry.severity) for code, entry in TOKU_REJECTION_CODES.items())
    if provider == "payku":
        messages = tuple(CatalogueEntry(provider, "internal_message", key, label, _PAYKU if key in _PAYKU_DOCUMENTED_KEYS else _UNREVIEWED) for key, label in PAYKU_CATEGORY_LABELS.items())
        statuses = tuple(CatalogueEntry(provider, "subscription_status", key, label, _PAYKU_STATUS) for key, label in PAYKU_SUBSCRIPTION_REJECTION_LABELS.items())
        return messages + statuses
    return ()


def lookup_entry(source: str, code: str, *, namespace: str = "provider_code") -> CatalogueEntry | None:
    """A numeric code never borrows another provider's label or an internal key."""
    _, provider = _provider(source)
    if not isinstance(code, str) or len(code) > 100:
        raise ValueError("Codigo invalido")
    if namespace not in {"provider_code", "internal_message", "subscription_status"}:
        raise ValueError("Espacio de codigos invalido")
    key = code.strip()
    if provider == "toku":
        parsed = parse_toku_response_code(key)
        key = parsed.detail if parsed else key
    return next((e for e in catalogue_entries(source) if e.namespace == namespace and e.key == key), None)


@dataclass(frozen=True, slots=True)
class RejectionTrace:
    source: str
    resource: str
    origin: str
    code_origin: str
    original_code: str | None = field(repr=False)
    original_reason: str | None = field(repr=False)
    normalized_code: str | None = field(repr=False)
    normalized_reason: str | None = field(repr=False)
    processor_code: str | None = field(repr=False)
    contract: Reference
    entry: CatalogueEntry | None
    matched_by: str
    reported_severity: str | None
    normalization_reference: str | None
    observation_reference: Reference | None
    derivation_reference: Reference | None
    review_reasons: tuple[str, ...]
    review_required: bool
    version: str = VERSION


def trace_rejection(source: str, *, origin: str, code_origin: str, code: str | None = None,
                    reason: str | None = None, resource: str = "payment") -> RejectionTrace:
    """Caller must declare origin; ambiguous legacy TCH provenance stays unknown.

    No raw glosa is certified by matching a code. matched_by describes exactly the
    evidence used for the catalogue lookup; other supplied evidence remains intact.
    """
    source, provider = _provider(source)
    if provider == "tch" and origin == "api":
        raise ValueError("TCH requiere evidencia de reporte o legado")
    if origin not in {"api", "report", "legacy"} or code_origin not in {"provider", "derived", "unknown"} or resource not in {"payment", "charge", "subscription"}:
        raise ValueError("Procedencia invalida")
    for value, maximum in ((code, 100), (reason, 1000)):
        if value is not None and not isinstance(value, str):
            raise TypeError("Evidencia debe ser texto o nula")
        if value is not None and len(value) > maximum:
            raise ValueError("Evidencia demasiado extensa")
    normalized_code, normalized_reason = (code or "").strip() or None, (reason or "").strip() or None
    entry, processor, reported, normalization, observation = None, None, None, None, None
    matched, review = "none", set()
    contract = {"virtualpos": _VP, "toku": _TOKU_API, "payku": _PAYKU, "tch": _TCH}[provider]
    if origin == "legacy":
        contract = _LEGACY_INPUT
        review.add("capture_origin_unverified")
    elif origin == "report" and provider != "tch":
        contract = _REPORT_INPUT
        review.add("capture_origin_declared")
    derivation = _DERIVED if provider == "tch" and code_origin == "derived" else None
    if normalized_code and code_origin != "provider":
        review.add("code_origin_"+code_origin)
    if provider == "toku":
        parsed = parse_toku_response_code(normalized_code)
        reported = parsed.severity if parsed else None
        glosa = normalize_processor_message(reason)
        normalized_reason, processor = (glosa.text or None, glosa.processor_code) if glosa else (None, None)
        normalization = "app/services/toku_rejection_codes.py:normalize_processor_message"
        if reason and len(reason.strip()) > 200:
            review.add("normalization_may_be_partial")
    if normalized_code and code_origin == "provider":
        entry = lookup_entry(source, normalized_code)
        if entry:
            matched = "provider_code"
        else:
            review.add("unknown_code")
    if provider == "payku":
        # Numeric gateway messages are codes, never an imported VP interpretation.
        if normalized_reason and re.fullmatch(r"-?\d{1,6}", normalized_reason):
            if normalized_code is None:
                normalized_code = normalized_reason
            elif normalized_code != normalized_reason:
                review.add("conflicting_code_fields")
            review.add("undocumented_numeric_code")
            observation = _PAYKU_OBSERVATION
            normalized_reason = None
        elif resource in {"payment", "charge"} and (key := payku_rejection_category(reason)):
            entry = lookup_entry(source, key, namespace="internal_message")
            matched = "documented_message"
        elif resource == "subscription" and (key := payku_subscription_rejection_status(reason)):
            entry = lookup_entry(source, key, namespace="subscription_status")
            matched = "subscription_status"
            review.add("subscription_status_not_attempt_reason")
    if reported and entry and reported != entry.severity:
        review.add("severity_conflict")
    if reported == "SU" or (entry and entry.severity == "SU"):
        review.add("success_code_not_rejection")
    if provider == "tch":
        review.add("bank_catalogue_unverified")
    if entry and entry.reference == _UNREVIEWED:
        review.add("catalogue_provenance_pending")
    if normalized_code is None and normalized_reason is None and not processor:
        review.add("missing_evidence")
    elif entry is None:
        review.add("unmapped_evidence")
    return RejectionTrace(source, resource, origin, code_origin, code, reason, normalized_code,
        normalized_reason, processor, contract, entry, matched, reported, normalization,
        observation, derivation, tuple(sorted(review)), bool(review))
