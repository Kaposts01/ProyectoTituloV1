# Catalogos y glosas con procedencia

TRC-RJ-01, 2026-12-07. Rama independiente desde main170078a. Consulta pura en `app/services/rejection_trace.py`, sin ML, ORM, configuracion o red. Version: `rejection-provenance-v1`. Desde ML-CAT-01 (2026-12-09) la taxonomia P1 (`app/ml/taxonomy.py`) no tiene catalogo propio: usa los mismos catalogos de `app/services` y solo agrega la categoria encima; `tests/test_ml_catalog_parity.py` exige paridad de codigos y de procedencia.

## Contrato

`catalogue_entries(source)` devuelve entradas inmutables con proveedor, namespace, clave, etiqueta de presentacion, gravedad si existe, referencia documental, alcance, fecha de revision y version. Las etiquetas son parafrasis internas; no se presentan como texto literal del proveedor.

`lookup_entry(source, code, namespace="provider_code")` busca solo en el proveedor indicado. Las categorias de mensajes Payku usan `internal_message`; los estados de suscripcion usan `subscription_status`, nunca se hacen pasar por codigos bancarios. No se traducen numeros de Payku usando VirtualPOS.

`trace_rejection(source, *, origin, code_origin, code=None, reason=None, resource="payment")` conserva por separado:

- `original_code/original_reason`: entrada exacta, sin reemplazarla por una etiqueta.
- `normalized_code/normalized_reason/processor_code`: valores preparados; Toku conserva tambien la gravedad informada y el codigo completo.
- `entry`: coincidencia de catalogo y su fuente; no acredita que el texto original sea equivalente a la etiqueta. `matched_by` indica si se uso codigo, mensaje documentado o estado de suscripcion.
- `contract`: contrato del formato o procedencia declarada. Un codigo reconocido no prueba que un archivo sea oficial. Reportes/legado no se reclasifican automaticamente como respuesta API.
- `observation_reference/derivation_reference`: respaldo separado para forma numerica observada de Payku o clave derivada TCH.
- `review_reasons/review_required`: faltantes, codigos sin mapear, procedencia ambigua, gravedad contradictoria y normalizacion posiblemente parcial.

Origen obligatorio: `api`, `report` o `legacy`. Origen del codigo obligatorio: `provider`, `derived` o `unknown`. Para datos existentes cuyo origen no se pueda demostrar, usar `unknown`; no adivinarlo por el aspecto del texto. TCH no admite origen API en este contrato local.

La fecha `reviewed_on` corresponde a la revision documental/de codigo de esta entrega, no al evento financiero ni a la fecha de vigencia del contrato. Las referencias historicas explicitan su limite: no se reabrieron reportes privados ni se repitieron consultas a cuentas.

## Cobertura y respaldo

| Canal | Entradas y evidencia | Limite |
|---|---|---|
| VirtualPOS | 27 claves del objeto de rechazo; -2122 separado como ejemplo documentado del adquirente. Se preserva la cuenta VP1/VP2 en la traza. | Otros -2xxx sin glosa homologada quedan sin mapear. La nueva etiqueta trazable de -11 identifica el limite de la marca; no reescribe el catalogo antiguo de presentacion. |
| Toku | 24 detalles de la hoja historica declarada por el modulo existente, mas 1051/2043/2044 del catalogo publico revisado. 27 entradas, no catalogo exhaustivo. | La hoja historica no se volvio a abrir. El suplemento no garantiza todos los productos/paises. Prefijo y gravedad del catalogo contradictorios exigen revision. |
| Payku | Siete grupos internos de mensajes documentados y tres respaldos de estado de suscripcion. | Los numeros negativos observados no tienen diccionario homologado aqui. Un estado de suscripcion solo coincide en ese recurso y queda marcado como respaldo, no causa de cada intento. |
| TCH | Glosa y codigo declarados por el llamador, con referencia al layout del ETL. Cero codigos bancarios homologados en este catalogo. | Una clave como FONDOS_INSUFICIENTES puede haber sido derivada; se conserva su origen, no se certifica como codigo oficial ni se cambia el esquema existente. |

Los tres detalles Toku tambien se incorporan al catalogo compartido del CRM para que sus formateadores existentes puedan resolverlos. Se mantienen firmas/imports previos. Se retiran de dos descripciones heredadas las afirmaciones mas especificas de tarjeta robada/instrumento no soportado que la documentacion publica actual no sustenta. No se cambia la glosa original persistida.

### Cambios visibles en pantalla (Toku)

La pantalla muestra el **titulo** del catalogo (`message`) via `format_rejection_reason`, no la descripcion. Por eso:

| Detalle | Antes | Despues |
|---|---|---|
| 1051 | Glosa del procesador tal cual (o el codigo si no habia glosa) | «Tarjeta bloqueada por primer uso o condición especial» |
| 2043 | Glosa del procesador tal cual | «Tarjeta restringida por lista de bloqueo» |
| 2044 | Glosa del procesador tal cual | «Tarjeta expirada» |
| 1011 | «Tarjeta rechazada» | «Tarjeta rechazada» (sin cambio visible; solo cambia la descripcion interna, que ya no dice «robada») |
| 2035 | «Transacción rechazada» | «Transacción rechazada» (sin cambio visible; la descripcion ya no dice «no soportada») |

Afecta Cobros, Pagos, Recuperador y exportaciones CSV que usan el motivo legible. Requiere aprobacion de los textos antes del merge (ficha de la Bandeja).

Una entrada agregada a los diccionarios VP/Toku/Payku sin respaldo explicitado en la capa trazable queda con referencia interna pendiente; no hereda automaticamente autoridad documental.

## Ejemplo sintetico

```python
from app.services.rejection_trace import trace_rejection

result = trace_rejection(
    "payku", reason="-11 ", origin="api", code_origin="provider"
)
assert result.original_reason == "-11 "
assert result.normalized_code == "-11"
assert result.entry is None
assert result.review_required
```

Este resultado no afirma el significado financiero de ese numero ni lo homologa con otro proveedor.

## Privacidad e integracion

El llamador debe sanear entradas antes de usar la funcion. Los campos originales y normalizados son restringidos y se excluyen del `repr`, pero siguen disponibles para trazabilidad; `dataclasses.asdict` no los anonimiza ni es un DTO publico autorizado. No se retienen valores en caches o logs globales. No hay probabilidades, recomendaciones o permisos de ejecucion.

La capa nueva todavia no esta conectada a endpoints, pantallas o persistencia. Los adaptadores por canal deben aportar campos, procedencia y evidencia real verificables; esta consulta no abre archivos ni reconstruye historia. Los cambios de extraccion/host-puerto y el almacenamiento de origen TCH requieren entregas posteriores. No basta con encender una bandera.

## Fuentes revisadas

- [VirtualPOS: objeto de rechazo](https://virtualpos.readme.io/reference/objeto-rechazo).
- [Ejemplo de adquirente conservado en el repo](virtualpos/resources/payments.md).
- [Toku: objeto Transaction](https://docs.trytoku.com/reference/transaction-object).
- [Toku: catalogo publico](https://docs.trytoku.com/reference/codigos-de-pago-rechazado).
- [Payku: Transaction](https://docs.payku.com/cl/api/transaction/).
- [Observaciones historicas Payku](payku/resources/rejection-reasons.md), [estados](payku/resources/statuses.md).
- [Contrato local TCH](tch.md) y `_code_from_reason` en scripts/etl_tch.py.

## Verificacion

77 pruebas puras aprobadas: trazabilidad, catalogo Toku y formato existente. Incluyen conflictos, aislamiento entre proveedores, claves internas/derivadas, mensajes largos, privacidad de repr e importacion sin runtime. Ruff completo aprobado. No se ejecutaron bases, aplicacion, migraciones, lecturas de proveedor, entrenamiento o pruebas con datos reales. La CI heredada de main permanece sin cambios, con backend y frontend habilitados. Durante la preparacion local no se ejecuto CI remota; su resultado se comprueba al publicar la rama y abrir un PR autorizado.
