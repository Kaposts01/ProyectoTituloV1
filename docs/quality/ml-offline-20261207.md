# ML-OFFLINE-01: entrega independiente y extractor revisable

Fecha: 2026-12-07. Rama local `codex/ml-offline-20261207`, creada desde master `924ef9e`. Fuente del ZIP: `79a3b5bad7744eaf60de65fdc67a314f6f29071e`; los commits de evidencia posteriores no cambian los bytes incluidos. Sin push ni PR.

## Entrega preparada

- ZIP para Windows AMD64/CPython3.14, con **72 archivos inventariados mas RELEASE.json**, incluidos **20 wheels**. 65.514.469 bytes (~62,5 MiB).
- SHA256: `050577e2abb7536e3be3ffc9612c9f02e522e85557d264179fe361e7e8361de8`.
- Copia lista para compartir en la carpeta original `.local/entregas/ML-20261207/synkmetrix-ml-offline.zip`, su `.sha256` y `LEEME.md`. Dentro del ZIP, la guia es README.md. No entregar los builds previos de diagnostico de la copia de trabajo.
- [Metadatos de release](assets/ml-offline-20261207/release.json) y [guia con comandos](../planning/ml-offline/GUIA-SOCIO.md).

La rama contiene el master del CRM por ascendencia, pero **su ZIP es un paquete separado por allowlist**, sin ese runtime. Incluye solo contratos puros necesarios de ML02/08, sus catalogos, herramientas de exportacion/planificacion/evaluacion, ejecutor15, extractor y pruebas seleccionadas. No incluye skills/AGENTS, .env, API, ORM, Alembic, configuracion del CRM, datos, claves o modelos aprendidos. El bootstrap crea un Git propio sin remoto para conservar procedencia/limpieza; no lleva la historia Git del CRM al paquete.

## Extractor y revision

`extract_snapshot show-sql` muestra SQL sin driver ni conexion. `collect` exige flag explicito, aprobacion privada, URL en variable de proceso, copia local en loopback5433 con nombre acotado y rol con SELECT sin privilegios de escritura/administracion. Solo queries fijas parametrizadas; repeatable read/read only, timeout30s/lock2s, limite sin truncado y rollback/cierre en finally. No lee dotenv, Settings, ORM o proveedores.

P1 selecciona codigo acotado/hash de glosa y relojes desde payment_rejection_details, nunca texto crudo o datos de persona. P2 enlaza esa evidencia/CorePayment con CoreCharge solo por IDs y fuente; no por RUT. Son candidatos, no historia financiera certificada: el estado actual no demuestra primer rechazo, importe conocido al calculo o pago neto completo. Joins sin relacion Core pueden excluir origen no materializado; la cobertura global se concilia por separado.

Los candidatos quedan HMAC firmados y todas las filas necesitan inclusion o exclusion explicita ligada a UUID/hash. No se infieren etiquetas por reglas o estados. P1 requiere texto generico saneado e historial de anotacion con segundo actor; P2 requiere revisar vinculos/netos y aportar cobertura/historia verificable por obligacion. Timestamps actuales no se retroceden para simular conocimiento pasado. El modo de este adaptador es retrospective-limited, no certifica point-in-time.

Prepare valida contrato ML04 y al menos una fila apta antes de emitir snapshot/recibo; export comprueba ese recibo para el adaptador SQL. Datos sin historia/etiquetas pueden bloquear todo el estudio. Para archivos historicos fuera de estas tablas sigue siendo necesaria su adaptacion al contrato revisado, no una migracion ni modificar flags para superar la guarda. La autoridad/autenticidad del revisor y la verdad de sus evidencias no se pueden demostrar con un booleano/HMAC del mismo custodio.

## Validacion ejecutada

| Comprobacion | Resultado |
|---|---|
| Suite fuente seleccionada, sin conftest de DB | **365 pruebas distintas aprobadas** (incluye8 del empaquetador/bootstrap). |
| Suite incluida, desde el ZIP descomprimido en entorno nuevo | **357 pruebas aprobadas**; no depende del checkout CRM. |
| Instalacion desde wheels | `pip install --no-index --find-links wheels --require-hashes -r requirements-offline.lock` exit0, veinte paquetes. |
| Dependencias instaladas | `pip check`: sin requisitos rotos. |
| Bootstrap/integridad | Inventario/hashes, Git local sin remoto y rechazo de reinicializacion; carpeta standalone limpia tras pruebas. |
| Ayudas/operaciones seguras | show-sql, train_models --help y export init-key exit0; ACL Windows privada comprobada sin revelar clave. |
| Calidad | Ruff completo con `--no-respect-gitignore app tests alembic scripts` pasa; diez bloques PowerShell de la guia parseados sin ejecutar sus acciones reales. |
| Alcance | Alembic/migraciones/modelos ORM/router/configuracion/proveedores identicos al master fijado. Skills personales: manifiesto31 entradas sin cambios. |

Pruebas SQL usan conexiones falsas, con negativos de rol/URL/limite/rollback y decisiones/contextos/cobertura. Pruebas de entrenamiento usan dobles inertes, no aprenden. No se invoco fit/calibrate/predict de estimadores reales ni se cargaron modelos serializados. Se verificaron gate/timeout con un hijo stdlib inofensivo. No se abrieron etiquetas de un estudio real.

No se conecto ni consulto una base, ni siquiera para comprobar esquema/SQL; esa validacion real queda con el socio. No se arranco CRM, scheduler o integraciones. No se certifican metricas, disponibilidad historica, cobertura, ausencia total de PII en datos del socio o rendimiento cientifico.

Context7 no estuvo disponible en esta sesion; se consulto documentacion oficial de PostgreSQL y psycopg sobre transacciones de lectura, enlazada en la guia. Esto no sustituye validar el SQL y el esquema de la copia del socio.

## Correcciones encontradas al verificar la entrega

1. En este equipo el directorio de usuario tambien pertenece a un repositorio Git. El bootstrap inicial demasiado restrictivo lo rechazo; ahora verifica inventario exacto, exige ausencia de .git propio y crea un repositorio solo dentro de la entrega nueva, sin cambiar el padre. Tiene regresion especifica.
2. La instalacion limpia detecto tzdata, dependencia Windows de psycopg que ya estaba instalada en el CRM. Se incluyo con version2026.3/hash verificado contra PyPI. Los cuatro wheels del extractor y los dieciseis cientificos estan fijados; no se oculto el problema instalando sin dependencias.

Los primeros ZIP eran candidatos de diagnostico y no son la entrega final. La validacion completa se repitio con el ZIP cuyo hash aparece arriba, desde una carpeta nueva, usando solo sus wheels. Las carpetas temporales con claves de prueba/datos sinteticos no se empaquetan ni se comparten.

## Pendientes del socio

Recibir ZIP/checksum, revisar codigo/SQL/privacidad, preparar copia y rol autorizado en su entorno, aportar etiquetas/evidencia/cobertura y protocolo/criterios. Ejecutar primero las pruebas y preflight; solo despues los comandos explicitos de entrenamiento de la guia. Conservar resultados privados, comparar referencias, congelar candidato y abrir test una vez. Compartir solo agregados revisados. La conexion operativa al CRM, carga segura de skops y migraciones de persistencia siguen fuera; HGB no elude el bloqueo de tipos no confiables del registro.
