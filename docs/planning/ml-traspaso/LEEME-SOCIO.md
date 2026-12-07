# Traspaso completo del desarrollo ML de SynkmetriX

Actualizacion para GitHub (2026-12-07): esta rama ahora es autocontenida. Para clonar e instalar sin ZIP u objetos Git antiguos, empezar por [ML-HANDOFF.md](../../../ML-HANDOFF.md). Este documento conserva el mapa de integracion; los pasos de recepcion del ZIP son solo la distribucion alternativa.

Fecha: 2026-12-07. **Esta es la entrega del desarrollo completo para que lo revises, entrenes con tus datos y adaptes a tu version mas avanzada del CRM.** No es solo el ejecutor de entrenamiento y no reemplaza tu repositorio.

No hay pesos entrenados: desarrollamos la taxonomia, contratos, datasets, evaluacion, pipelines y ejecutor, mas la infraestructura de integracion y pruebas. Los modelos cientificos aun deben entrenarse y validarse con tus datos. Las piezas operativas siguen bajo guardas sinteticas; no se presentan como inferencia real lista para produccion.

## 1. Que recibir

El ZIP completo y su .sha256 externo. Extraer en una carpeta nueva de revision, **fuera de la carpeta del CRM**. No copiar ni ejecutar todo encima de tu sistema.

| Carpeta | Contenido y uso |
|---|---|
| `ENTRENAMIENTO/` | ZIP autocontenido ya verificado, sus veinte wheels y guia interna para instalar sin internet, preparar datos, entrenar/calibrar/evaluar. Requiere Windows AMD64, CPython3.14 y Git instalados. |
| `integracion/archivos-nuevos/` | Todos los modulos nuevos de ML, servicios, modelos ORM, rutas, piloto frontend, CLI y locks, en su ruta de destino. Revisar antes de copiar: un archivo nuevo para nuestro master puede existir ya en tu version. |
| `integracion/parches/` | Solo los cambios ML en archivos que ya existen: configuracion, router, RBAC, metadata Alembic y conexiones frontend. No son copias completas antiguas de esos archivos. |
| `integracion/pruebas/` | Todas las pruebas ML y del piloto en formato `.reference`, conservando su contenido. No se autodetectan al abrir el paquete; restaurar nombre/ruta unicamente en una copia de pruebas autorizada. |
| `integracion/migraciones-a-reconciliar/` | Cuerpos originales de las migraciones locales y referencias de master, como `.reference`. Material para resolver diferencias, **no un directorio Alembic listo para ejecutar**. |
| `integracion/referencias/` | Si un archivo ya existia en el master fijado, se conserva aqui como referencia, no como reemplazo automatico. |
| `historial/` | Contratos ML02/15, plan, definiciones y ADR-002 Proposed originales. Contexto historico; comandos/estados viejos no sustituyen esta guia ni la del entrenamiento. Se excluye el informe/JSON con agregados de nuestra QA. |
| `ENTREGA.json` y `integracion/destino-base.json` | Inventario, hashes, origen, finalidad y fingerprints de los archivos de destino. No incluyen datos de socios, glosas, claves o configuracion real. |
| `verificar_entrega.py` | Verifica integridad y compara archivos de tu version en modo lectura. No importa el CRM ni toca bases. |

Se excluyen las skills personales, .env reales, caches, logs, bases, snapshots, claves, archivos de proveedores y modelos entrenados. La entrega completa incluye el ZIP offline anterior; **no necesitas pedir ambos por separado**.

## 2. Fuentes exactas y precedencia

- CRM de referencia: master `924ef9e4f33d0a24d57065d624ea9b1fb3f87753` (incluye rescate UX PR60/61).
- Desarrollo ML01/15 original: `f528bab0392bbc89e425f1ce0d0049a93442967a`.
- Correcciones del ejecutor/exportador y extractor/paquete offline: `79a3b5bad7744eaf60de65fdc67a314f6f29071e`. Para modulos puros compartidos **prevalece esta version**, registrada por archivo en el manifiesto. No recuperar export_dataset antiguo sobre el nuevo: perderias la comprobacion del recibo de revision.
- ZIP interno de entrenamiento: SHA256 `050577e2abb7536e3be3ffc9612c9f02e522e85557d264179fe361e7e8361de8`.

Tu version puede ser posterior o distinta. Los hashes del destino permiten reconocerlo; no asumimos que cualquier archivo que difiera sea incorrecto. Conserva tus avances de autenticacion Google, reportes, busqueda/RUT, identidad, permisos y UX. No hagas merge completo de nuestra rama antigua ni reemplaces AppCore/config/RBAC/router/env.py con sus versiones antiguas.

## 3. Verificar sin ejecutar modelos o tocar bases

Antes de extraer, compara Get-FileHash del ZIP con el .sha256 recibido. El checksum detecta corrupcion, no autentica por si solo a un remitente desconocido. Dentro de la carpeta extraida:

```powershell
py -3.14 .\verificar_entrega.py
if ($LASTEXITCODE -ne 0) { throw 'Entrega incompleta o alterada.' }
py -3.14 .\verificar_entrega.py --repo 'C:\RUTA\A\TU\CRM'
```

La segunda orden compara solo archivos de codigo/plantillas previstos; no lee .env, inicia servicios, aplica parches, extrae datos, entrena o ejecuta migraciones. `matches-reference` indica igualdad con el master fijado; `new-target` indica que el destino aun no existe; `review-required` o `missing-base-file` exigen revisar diferencias. Codigo3 es revision requerida, no una orden de sobrescribir. Ejecutar la verificacion del paquete antes de descomprimir el ZIP interno en **otra carpeta nueva**.

## 4. Mapa de todo el desarrollo y dependencias

| Entrega | Archivos/pieza principal | Estado real y relacion con tu sistema |
|---|---|---|
| ML01/02 | Auditor de viabilidad, taxonomy.py y catalogos existentes | Reglas puras con abstencion y restricciones. No requieren migraciones ni modelos ajustados; revisar vocabulario por proveedor. |
| ML03 | annotation_contract, rejection_annotations y modelo de revisiones | Contrato puro reutilizable; persistencia requiere reconciliar esquema, actores y revisores. No autoetiquetar usando la regla que despues se evalua. |
| ML04/05 | temporal_dataset, export_snapshot, dataset_export/export_files | Contratos temporales/privacidad y exportacion privada. Necesitan evidencia verificable, no estados actuales tratados como historia. |
| ML06/07 | evaluation_protocol/package/metrics, model_evaluation y CLI | Cortes train/calibration/selection/test, criterios previos, seleccion y apertura de test unica. No entrenan por si mismos. |
| ML08 | pipelines, artifacts, modelos/servicio de registro | Fabricas y verificacion; registro y aprobacion con trazabilidad. Carga segura y publicacion real no implementadas. |
| ML09 | recommendation y ml_core_reader | Motor conservador en sombra, estados/restricciones/cobertura. Lector acotado del Core, no acredita conciliacion financiera. No genera probabilidad aprendida operativa. |
| ML10 | batch_contract, ml_batch, ml_batches | Lotes idempotentes, reservas/fencing/reanudacion. Solo sinteticos/_test, bandera false. No hay hook operativo de ETL/scheduler. |
| ML11 | routes/ml.py, ml_permissions, parches router/RBAC/config | API protegida por actor/CSRF/permisos y cuenta. Solo sintetica/_test; no tiene rutas train/predict/activate ni consume modelos reales. |
| ML12 | RecoveryPilot, pilotContract, recoveryPilot.css y conexiones frontend | Piloto TCH separado de gestion, solo lectura/sintetico y apagado. No representa probabilidades aprendidas reales. |
| ML13 | monitoring y monitor_rejections | Ventanas/drift/calidad y candidatos sujetos a revision. Uso real/umbrales y captura requieren validacion; sin reentrenamiento automatico. |
| ML14 | prospective, ml_prospective y measure_prospective | Cohortes/ledger/seguimiento descriptivo a30dias. Sintetico/_test, sin instrumentacion operativa ni atribucion causal. |
| ML15 + extractor | training/runtime/limits, train_models, extract_snapshot y report_results | Ejecutor offline para tu entorno real autorizado: ajustar, calibrar P2 y generar predicciones/evidencia. No instala esos modelos en el API del CRM. |

La columna de limites describe restricciones reales del codigo; no basta con cambiar synthetic a reviewed-real, quitar _test o encender flags para habilitarlo en produccion. Si ya tienes piezas equivalentes, contrastar contratos y adaptar los puntos de entrada, sin duplicar tablas, roles o procesos.

## 5. Orden propuesto para integrarlo con TU version

1. **Inventariar tu avance en una rama propia.** Revisar diffs del destino, campos Core, cuenta/proveedor, autenticacion/CSRF, permiso de lectura y tus migraciones aplicadas. Esta lectura de archivos no demuestra el estado de una base.
2. **Entrenamiento independiente primero.** Extraer el ZIP interno en otra carpeta, seguir su README: instalar sin internet, revisar SQL/privacidad, autorizar copia/rol de lectura, generar candidatos, revisar etiquetas/vinculos/cobertura, exportar dataset, fijar protocolo y entrenar en tu equipo. No necesitas integrar migraciones ML para hacerlo.
3. **Revisar taxonomia y contratos.** Decidir cuales reutilizar en tu modelo de datos; conservar los identificadores y cuentas de origen. No asociar personas o pagos solo por RUT/correo.
4. **Persistencia y API en un entorno descartable.** Reconciliar la cadena y operaciones de migracion con evidencia de lo que ya esta aplicado, despues registrar modelos en metadata y probar permisos/revisiones/lotes/rollback sobre una base nueva de pruebas. No ejecutar pytest de persistencia sobre tu base real o copia con datos: el conftest del CRM puede recrear public.
5. **Completar la inferencia real.** Seleccionar solo el artefacto aceptado por ML07, verificar hashes/entorno/origen y preparar un cargador seguro aislado, contrato de prediccion con el mismo preprocesamiento, limites, abstencion/fallback y rollback operativo. Estas piezas no estan completas en nuestro desarrollo; si las tienes en tu sistema, adaptar el puente a su contrato. No usar pickle/joblib ni aprobar automaticamente tipos skops desconocidos. HGB TreePredictor esta bloqueado por defecto en skops0.16.
6. **Conectar tus flujos y UI.** Despues del commit de ETL, definir despacho de lotes sin duplicados, permisos por cuenta, resultados persistidos y piloto de lectura. Validar que las probabilidades son reales y calibradas antes de mostrarlas como tales; nunca reutilizar valores de fixtures. Monitoreo y seguimiento necesitan captura futura acordada, no solo historico.
7. **Aceptacion y despliegue separados.** Revisar metricas/cobertura por canal, rendimiento, privacidad, pruebas de error/sin permisos/datos ausentes y rollback. Entrenar no autoriza cobrar, reintentar cargos o cambiar proveedores.

No hay instalador que active todo, ni se entregan instrucciones para saltarse las guardas. El objetivo es darte el desarrollo completo y sus contratos para adaptar tu sistema sin perder lo que ya avanzaste.

## 6. Como revisar los parches

Se incluyen seis parches secuenciales, extraidos solo de los commits ML y solo para archivos existentes:

| Parche | Punto de integracion |
|---|---|
| 01-910873c | Import de anotaciones en metadata Alembic. |
| 02-a63ea99 | Import de registro de artefactos en metadata. |
| 03-535c007 | Imports de lotes y bandera de lotes false en config/plantilla. |
| 04-120849c | Montaje API ML, permisos/RBAC y bandera API false. |
| 05-6619114 | Contexto de propietario y entrada al piloto frontend. |
| 06-3008900 | Imports de ledger prospectivo en metadata. |

No tienen migraciones aplicables ni reemplazos completos de archivos compartidos. Son material de revision: el montaje API y los imports ORM **no se aplican hasta resolver esquema/dependencias**. La comprobacion textual de parches no acredita compatibilidad funcional o de base.

En una copia desechable de codigo basada en tu version puedes comprobar un parche sin aplicarlo:

```powershell
git apply --check 'C:\RUTA\A\LA\ENTREGA\integracion\parches\01-910873c.patch'
```

Los siguientes dependen de los anteriores; evaluar cada uno sobre el resultado revisado previo. No ejecutar git am en bloque ni copiar el directorio archivos-nuevos en bloque. Si el archivo ya existe, revisar y combinarlo en lugar de sobrescribirlo. Tu README/AGENTS/skills y memorias del sistema no se reemplazan por esta entrega.

## 7. Migraciones: conflicto conocido que necesita una decision propia

Referencia master: `0081 -> 20261117_0082` (indice VP) `-> 20261118_0083` (scope_client_attributes) `-> 20261119_0084` (Google) `-> 20261120_0085` (reportes).

Original local: `0081 -> 20261118_0082` (scope_client_attributes) `-> 20261124_0083` (anotaciones) `-> 20261125_0084` (artefactos) `-> 20261125_0085` (lotes) `-> 20261125_0086` (permisos) `-> 20261125_0087` (prospectivo).

Los cuerpos upgrade/downgrade de scope_client_attributes son equivalentes, pero tienen identificadores/padres distintos. Se conservaron ambos para revisar, **no para aplicar la operacion dos veces**. No renumerar ni cambiar padres de migraciones aplicadas. Un merge de heads por si solo tampoco decide que DDL corresponde ejecutar. Primero inventariar por entorno lo aplicado y el esquema real; despues acordar la reconciliacion y probarla en una base descartable con respaldo. No ejecutamos ni definimos una reparacion destructiva sobre tu base.

## 8. Pruebas, evidencia y siguientes resultados

El entrenamiento interno ya se verifico sin internet: 357 pruebas puras desde el ZIP y365 en su rama fuente, sin aprender o cargar modelos. El resto de pruebas ML se incluye como codigo de referencia: las PG/API/ledger requieren base **descartable** y configuracion sintetica revisada; las del piloto requieren adaptar primero el frontend. Sus resultados historicos en documentos no certifican tu version ni se repitieron contra bases para este traspaso.

Los .reference son archivos de texto con su contenido completo y hash/origen. Restaurar la extension/ruta solo despues de revisar el tipo de prueba y sus fixtures. Nunca ejecutar pytest en una copia con tus datos. No se entrega conftest antiguo para reemplazar el tuyo; conserva tus guardas y revisa los requisitos de las pruebas ML.

Devolver despues: commit/version destino, cambios que ya tenias, decisiones de migracion/datos, resultados de tests aislados, metricas reales revisadas y limitaciones. No necesitas enviarnos tu base, claves o dataset; basta evidencia agregada aprobada. Este paquete no incluye habilidades personales ni requiere instalarlas.


## 9. Comprobaciones de este traspaso

Se comprobaron doce pruebas del empaquetador/verificador,514 pruebas puras al reunir el nucleo completo con los contratos nuevos y aplicacion textual secuencial de los seis parches sobre archivos del master fijado. Se reviso sintaxis de79 referencias Python y5archivos TS/TSX, sin importar/arrancar los componentes de aplicacion. No se ejecutaron bases, migraciones, API, piloto o entrenamiento real para esta entrega. La sintaxis, un parche aplicable y pruebas puras no certifican tu integracion funcional, esquema o modelos entrenados.

El programa de construccion va como referencia; para reconstruirlo se necesita una copia con los objetos Git de origen indicados. Para revisar/integrar el contenido entregado no necesitas esa historia: los archivos, sus hashes, referencias y cambios ML estan incluidos. La entrega no sustituye las skills, reglas o contexto de trabajo de tu equipo.
