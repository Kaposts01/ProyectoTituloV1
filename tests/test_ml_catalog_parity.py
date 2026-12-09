"""Un catálogo por canal (app/services) es la fuente única; la taxonomía P1 solo agrega la categoría encima.

Si alguien agrega un código al catálogo sin decidir su categoría P1, o una regla P1 para un código que el catálogo
no tiene, estas pruebas fallan. TCH no tiene catálogo de códigos (solo frases de borrador) y queda fuera.
"""

from app.ml import taxonomy
from app.services import rejection_trace
from app.services.payku_rejection_codes import (
    PAYKU_CATEGORY_LABELS,
    PAYKU_SUBSCRIPTION_REJECTION_LABELS,
)
from app.services.toku_rejection_codes import (
    TOKU_PUBLIC_SUPPLEMENT_CODES,
    TOKU_REJECTION_CODES,
)
from app.services.vp_rejection_codes import (
    VP_ACQUIRER_REJECTION_LABELS,
    VP_REJECTION_LABELS,
)


def test_virtualpos_catalogue_and_p1_layer_have_the_same_codes() -> None:
    assert set(taxonomy._VP) == set(VP_REJECTION_LABELS)


def test_toku_catalogue_and_p1_layer_have_the_same_codes() -> None:
    assert set(taxonomy._TOKU_LAYER) == set(TOKU_REJECTION_CODES)


def test_toku_p1_severity_comes_from_the_catalogue() -> None:
    expected = {"TE": "temporary", "PE": "permanent", "UE": "unknown", "SU": "unknown"}
    for code, entry in TOKU_REJECTION_CODES.items():
        assert taxonomy._TOKU[code].severity.value == expected[entry.severity], code


def test_payku_catalogues_and_p1_layers_have_the_same_keys() -> None:
    assert set(taxonomy._PAYKU) == set(PAYKU_CATEGORY_LABELS)
    assert set(taxonomy._PAYKU_SUBSCRIPTION) == set(PAYKU_SUBSCRIPTION_REJECTION_LABELS)


def test_provenance_sets_cover_exactly_the_catalogue() -> None:
    # La procedencia es explícita a propósito (un código nuevo cae en «sin revisar»), pero no puede desfasarse del
    # catálogo: al agregar un código hay que decidir también su procedencia.
    assert rejection_trace._TOKU_REPORT_CODES | TOKU_PUBLIC_SUPPLEMENT_CODES == set(TOKU_REJECTION_CODES)
    assert not rejection_trace._TOKU_REPORT_CODES & TOKU_PUBLIC_SUPPLEMENT_CODES
    assert rejection_trace._VP_PUBLIC_CODES | set(VP_ACQUIRER_REJECTION_LABELS) == set(VP_REJECTION_LABELS)


def test_taxonomy_has_no_private_code_tables_outside_the_layers() -> None:
    # Ningún diccionario de la taxonomía indexado por código puede vivir fuera de las capas revisadas aquí.
    code_tables = {name for name, value in vars(taxonomy).items()
                   if isinstance(value, dict) and name.startswith("_") and not name.startswith("__") and name not in {"_PHRASES", "_TOKU_SEVERITY"}}
    assert code_tables == {"_VP", "_TOKU_LAYER", "_TOKU", "_PAYKU", "_PAYKU_SUBSCRIPTION"}
