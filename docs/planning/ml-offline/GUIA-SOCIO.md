# SynkmetriX ML: entrega offline para el socio

Fecha: 2026-12-07. Codigo de entrenamiento y extractor revisable, **sin modelos entrenados ni datos reales incluidos**. Trabaja en una carpeta nueva fuera del CRM. No requiere integrar las migraciones ML, arrancar API, scheduler o frontend. No copiar este ZIP encima del repositorio operativo.

## 1. Que contiene y que debes revisar

Incluye contratos/dataset, taxonomia, etiquetas contextuales independientes, exportacion privada, particiones temporales, evaluacion ML-07, pipelines y ejecutor ML-15, extractor, pruebas puras y 19 wheels con hashes. P1 clasifica motivos con TF-IDF/logistica; P2 compara logistica/HistGradientBoosting para pago completo a treinta dias y calibra con sigmoid separado. Las reglas y la prevalencia son referencias, no modelos adicionales entrenados.

No contiene API, ORM, migraciones, .env, claves, filas del CRM, skills, snapshots, corridas, artefactos aprendidos o cargador operativo. La carpeta wheels permite instalar dependencias sin internet; debes tener **Windows AMD64, CPython 3.14 y Git** ya instalados. Otro sistema requiere otro lock y revision; no renombres wheels para superar incompatibilidades.

La entrega es funcional en cuanto a codigo y contratos. Su aptitud para tus datos es condicional: necesitas etiquetas humanas independientes P1 y evidencia verificable de primer rechazo/vinculo/neto/seguimiento P2. Las pruebas sinteticas no certifican modelos reales. No se entreno en el equipo del autor.

## 2. Verificar e instalar sin internet

Recibe el ZIP y su archivo .sha256 del autor; compara el resultado antes de extraer. Un hash detecta corrupcion, no autentica por si solo a un remitente desconocido.

```powershell
Get-FileHash -Algorithm SHA256 .\synkmetrix-ml-offline.zip
Get-Content .\synkmetrix-ml-offline.sha256
```

Extrae con el explorador en una carpeta NUEVA fuera de la carpeta del CRM, entra en ella y ejecuta:

```powershell
py -3.14 .\scripts\ml\bootstrap_offline.py
if ($LASTEXITCODE -ne 0) { throw 'Inventario o hashes no coinciden.' }
py -3.14 .\scripts\ml\bootstrap_offline.py --init-git
if ($LASTEXITCODE -ne 0) { throw 'No continúes: usa una carpeta nueva fuera del CRM.' }
py -3.14 -m venv .local/env
$pythonML = '.\.local\env\Scripts\python.exe'
& $pythonML -m pip install --no-index --find-links .\wheels --require-hashes -r requirements-offline.lock
if ($LASTEXITCODE -ne 0) { throw 'Instalación offline incompleta.' }
& $pythonML -m pip check
if ($LASTEXITCODE -ne 0) { throw 'Dependencias incompatibles.' }
& $pythonML -m pytest tests --noconftest --basetemp=.local/test-socio -q
if ($LASTEXITCODE -ne 0) { throw 'Conserva el error saneado antes de seguir.' }
```

Bootstrap solo verifica archivos y crea un Git LOCAL sin remoto para registrar procedencia/limpieza que exigen los CLI. No hace fetch/push, instala dependencias, lee bases o entrena. No requiere tus datos de identidad Git y no altera tu Git global. Si la carpeta padre ya pertenece a otro repositorio (por ejemplo, el directorio de usuario), crea un repositorio propio solo dentro de la entrega verificada; rechaza reinicializar un .git ya presente. La revision local obtenida puede diferir entre equipos; RELEASE.json conserva ademas el commit fuente de la entrega y los hashes de codigo/wheels.

La suite incluida es pura: pruebas de modelos con dobles inertes, no fit/predict de estimadores reales. `--noconftest` evita cualquier inicializador del CRM. No ejecutar una suite del CRM sobre una base con datos para validar esta entrega.

## 3. Custodia privada y autorizacion

```powershell
& $pythonML -m scripts.ml.export_dataset init-key
if ($LASTEXITCODE -ne 0) { throw 'No se pudo preparar almacenamiento privado.' }
& $pythonML -m scripts.ml.extract_snapshot show-sql --task p1
& $pythonML -m scripts.ml.extract_snapshot show-sql --task p2
```

Crear la clave una sola vez. Todos los argumentos de archivos de datos son relativos a `.local/ml-private`, con ACL privadas, rechazo de enlaces y escritura exclusiva. Ignorado por Git no significa anonimo. UUID, hashes de glosas y cantidades siguen siendo restringidos; no compartirlos automaticamente. No guardar claves/credenciales/glosas en comandos, logs, Git o chat.

Prepara privadamente `approvals/lectura.txt`: responsable, copia autorizada, alcance/fuentes, fecha de corte, SQL revisado, retencion, privacidad, justificacion de rol y referencia a respaldo/evidencia. El codigo comprueba contenido no vacio y su hash, no puede verificar autoridad humana. La revision de acceso real queda en tu equipo.

## 4. Que consulta el extractor

`show-sql` no conecta ni importa el driver. `collect` necesita `--execute-read`, aprobacion privada y `ML_EXTRACT_DATABASE_URL` configurada privadamente en el proceso, sin imprimirla. Solo admite una copia local en loopback:5433 con nombre `crm_qa_*` o `crm_ml_copy_*`; rechaza `crm`, hosts remotos y opciones extra de URL. El nombre no demuestra aislamiento: verifica previamente que realmente es la copia autorizada; no renombres produccion para pasar la guarda.

Requiere un rol dedicado con SELECT y sin privilegios de escritura sobre las tablas consultadas; rechaza superusuario/creacion de bases/roles/replicacion/bypass RLS. Su administrador prepara la copia/rol por el procedimiento aprobado; **este paquete no crea usuarios, tablas, vistas o roles**. No uses las credenciales del backend.

- P1: `public.payment_rejection_details`, fuente/cuenta, UUID interno, tipo de recurso, codigo acotado, hash SHA256 de la glosa calculado en PostgreSQL y relojes. Nunca obtiene la glosa cruda, payloads, nombres, RUT, correo o telefono. Codigos no seguros quedan nulos y requieren exclusion/revision. El socio revisa las glosas en su entorno autorizado y aporta solo texto generico saneado.
- P2: esa tabla enlazada a `core_charges` por fuente e ID externo y `core_payments` enlazado por charge_id y misma fuente. Solo devuelve candidatos con UUID internos, monto/moneda/relojes. No usa RUT/correo para enlazar y no asigna clase por el estado actual.
- Los joins internos omiten registros sin relacion Core verificable; la extraccion no certifica cobertura de todos los reportes/proveedores. Conciliar volumen excluido/no materializado por fuente antes de declarar el conjunto representativo. Revisar especificamente cuentas VirtualPOS y TCH.
- `available_at` toma el mayor reloj de captura/verificacion/actualizacion implicado. No se retrocede al timestamp del proveedor para aparentar disponibilidad pasada. No exporta fecha de vencimiento actual como variable historica.

Abre **REPEATABLE READ READ ONLY**, verifica destino/modo/rol, aplica timeout de sentencia30s y bloqueo2s, consultas parametrizadas de allowlist, limite acotado de filas y **ROLLBACK incluso ante error**. No tiene SQL configurable ni ejecuta EXPLAIN ANALYZE. Exceder el limite falla, no trunca. Solo consulta; PostgreSQL puede generar actividad interna/logs/cache por una lectura, no cambia filas/esquema del CRM. Documentacion: [PostgreSQL](https://www.postgresql.org/docs/17/sql-set-transaction.html), [psycopg](https://www.psycopg.org/psycopg3/docs/basic/transactions.html).

Ejemplo, **solo despues de revisar y autorizar esa lectura en tu equipo**:

```powershell
if (-not $env:ML_EXTRACT_DATABASE_URL) { throw 'Configura la conexión privadamente; no la pegues en el comando.' }
try {
  & $pythonML -m scripts.ml.extract_snapshot collect --task p2 --source virtualpos1 --source toku --source tch --as-of '2026-12-07T00:00:00Z' --expected-database crm_qa_socio --maximum 10000 --approval-reference approvals/lectura.txt --destination candidates/p2.json --execute-read
  if ($LASTEXITCODE -ne 0) { throw 'Lectura incompleta: revisar permisos, esquema, alcance o límites.' }
} finally {
  Remove-Item Env:ML_EXTRACT_DATABASE_URL -ErrorAction SilentlyContinue
}
& $pythonML -m scripts.ml.extract_snapshot review-template --candidate candidates/p2.json --destination reviews/p2.json
if ($LASTEXITCODE -ne 0) { throw 'No continuar sin plantilla vinculada al corte.' }
```

Fija las fuentes/cuenta, corte UTC y maximo segun el estudio; son ejemplos. No hay scheduler ni lectura automatica. No hay paginacion incremental que altere el corte: si excede el maximo, revisar alcance/recursos y acordar un estudio distinto. Las tablas/campos provienen del master924ef9e; si tu esquema difiere se detiene, no lo migra.

## 5. Revisar candidatos: ninguna etiqueta se inventa

`candidates/p2.json` es HMAC firmado; no editarlo. Editar solo la plantilla `reviews/p2.json` de forma privada. Nace **sin aprobar**, sin clases y con revision pendiente en cada fila. No es suficiente reemplazar globalmente false por true.

Cada decision referencia exactamente row_id y row_sha256. Todas las filas necesitan una decision; una omision o cambio de fingerprint falla. Para excluir: include=false y exclusion_reason uno de `privacy`, `missing_clock`, `unverified_link`, `unverified_history`, `no_label`, `not_eligible`. Mantener conteos y justificar sesgo de seleccion con el responsable.

Para incluir: include=true, exclusion_reason=null y evidence_verified=true solo tras revisar evidencia. En P2 esto declara verificados enlace a la misma obligacion, importe conocido al calculo y resultado financiero neto; **el SQL no lo acredita**. Mantener context=null y elegir kind `rejection`, `confirmed_full_payment`, `partial_payment`, `reversal` o `ambiguous` segun la evidencia; una fila de pago no puede convertirse en rechazo. No afirmar pago completo por un estado paid sin conciliacion; parciales/reversas/ambiguedad se conservan para que ML-04 excluya la obligacion.

Completar `coverages` por obligacion, sin inferirlas de la ultima sincronizacion. Cada entrada lleva exactamente:

```text
evidence_id: UUID de la evidencia revisada
source: misma cuenta/proveedor
obligation_id: UUID de obligacion incluido
observed_from / observed_through / available_at: ISO8601 con zona verificable
complete / reconciled / history_complete: booleanos respaldados por evidencia
```

Se exige historia suficiente para acreditar primer rechazo y treinta dias completos, tanto positivos como negativos. Falta de pago sin cobertura no es cero. No asignar history_complete a una tabla de estado actual solo por tener muchas filas. Probar enlaces y conciliar contra historico/reportes bajo tu custodia.

P1 se prepara en un corte separado con task=p1. En cada fila incluida kind=null y context con estos campos: `source`, `resource_type`, `processor`, `code`, `processor_code`, `normalized_text`, `normalization_version="reason-context-v1"`, `taxonomy_version="reason-taxonomy-v1-draft"`, `privacy_reviewed=true`. Fuente/recurso/codigo deben coincidir con el candidato. Usar un procesador real revisado (token minusculo), texto generico saneado de max200 caracteres, sin nombres, numeros, correos o PAN. El hash vincula la glosa original bajo custodia, no la anonimiza ni demuestra por si solo que la generalizacion sea correcta.

`reviews` P1 usa exactamente `context`, `revision`, `decision`, `category`, `reviewed_at`, `actor_id`. Debe incluir historial consecutivo desde draft, luego approved por otro actor UUID con la misma categoria, con fechas verdaderas. Clases: FUNDS/LIMIT/TECH/EXPIRED/BLOCKED/INVALID/FRAUD/ISSUER; no inferirlas automaticamente con la taxonomia para evaluar contra sus propias etiquetas. Declarar review_history_complete=true solo tras revisar ese historial. No se requieren tablas ML de anotacion: el archivo privado permite aportar la evidencia sin migraciones.

Completar privacy_reviewed/policy_reviewed tras revision, mantener study_mode=`retrospective-limited`. El adaptador de tablas actuales **no certifica point-in-time**. Si se anotan motivos hoy, no inventar fechas antiguas para que entren en train: los cortes de ML-06 exigen disponibilidad de etiquetas en cada etapa.

```powershell
& $pythonML -m scripts.ml.extract_snapshot prepare --candidate candidates/p2.json --review reviews/p2.json --destination snapshots/p2.json
if ($LASTEXITCODE -ne 0) { throw 'Sin dataset apto: resolver evidencia, no forzar etiquetas.' }
& $pythonML -m scripts.ml.export_dataset export --snapshot snapshots/p2.json --destination exports/p2 --scope estudio-socio-p2 --allow-reviewed-real
if ($LASTEXITCODE -ne 0) { throw 'Exportación rechazada: no entrenar.' }
& $pythonML -m scripts.ml.export_dataset verify --destination exports/p2
if ($LASTEXITCODE -ne 0) { throw 'Paquete no verificado.' }
```

Prepare revalida ML-04, exige al menos una fila apta y escribe snapshot mas recibo HMAC de revision/conteos; export comprueba ese recibo para este adaptador. Una salida parcial no se usa. Su firma vincula lo revisado al corte, no sustituye la verificacion de negocio.

**Si tus archivos historicos contienen evidencia que ya no existe en las tablas actuales**, este SQL conservador puede excluir el estudio completo. No cambies relojes o flags para evitarlo: preparar un snapshot ML-04 desde esos archivos mediante un adaptador de fuente revisado, o definir captura prospectiva. El paquete incluye `app/ml/export_snapshot.py` como esquema estricto y el exportador para consumir ese snapshot revisado, sin depender de migraciones. La representatividad/datos historicos insuficientes son bloqueos de datos, no se corrigen con entrenamiento.

## 6. Protocolo y criterios antes del entrenamiento

```powershell
& $pythonML -m scripts.ml.prepare_evaluation init-protocol --task p2 --destination protocols/p2.json
```

Editar privadamente protocols/p2.json: fechas UTC crecientes de train/calibration/selection/test, fuentes, grupos, minimos, criterios agreed y hash del acuerdo; semilla, intentos y recursos. Los valores iniciales son borradores, no criterios aprobados. 60 segundos/1024MB pueden ser insuficientes para verificar ACL/importar/ajustar datos completos; dimensionar antes de inspeccionar test. No mover cortes para esconder fallos.

```powershell
& $pythonML -m scripts.ml.prepare_evaluation plan --bundle exports/p2 --protocol protocols/p2.json --destination plans/p2.json
if ($LASTEXITCODE -ne 0) { throw 'Plan bloqueado o incompleto.' }
& $pythonML -m scripts.ml.evaluate_models init-criteria --plan plans/p2.json --destination criteria/p2.json
```

Completar criterios privados: clases, minimos por clase/unidad independiente, bootstrap, bins, regla de comparacion, acuerdo vinculado. No fijarlos mirando test. Guardar aprobacion especifica en approvals/entrenamiento-p2.txt. Las cuatro particiones conservan disponibilidad temporal, purga y aislamiento por grupo; una firma o codigo0 no demuestra potencia estadistica.

## 7. Entrenar en TU equipo, de forma explicita

**Esta seccion si entrena y calibra. No se ejecuto durante la preparacion de la entrega.**

```powershell
$estudioML = @('--bundle','exports/p2','--plan','plans/p2.json','--protocol','protocols/p2.json','--criteria','criteria/p2.json')
& $pythonML -m scripts.ml.train_models preflight @estudioML --candidate logistic
if ($LASTEXITCODE -ne 0) { throw 'Contrato o soporte insuficiente.' }
& $pythonML -m scripts.ml.train_models run @estudioML --candidate logistic --destination runs/p2-logistic --approval-reference approvals/entrenamiento-p2.txt --execute --allow-reviewed-real
if ($LASTEXITCODE -ne 0) { throw 'Intento incompleto: conservar evidencia y detenerse.' }
& $pythonML -m scripts.ml.train_models run @estudioML --candidate hist_gradient_boosting --destination runs/p2-hgb --approval-reference approvals/entrenamiento-p2.txt --execute --allow-reviewed-real
if ($LASTEXITCODE -ne 0) { throw 'Intento incompleto: conservar evidencia y detenerse.' }
& $pythonML -m scripts.ml.train_models verify @estudioML --run runs/p2-logistic
if ($LASTEXITCODE -ne 0) { throw 'Integridad no comprobada.' }
```

Pipeline solo train, sigmoid P2 sobre calibration separada con base congelada. No se usan etiquetas selection/test para ajustar. Semilla y entorno fijados, presupuesto de intentos por plan incluso si fallan, worker limitado Windows con gate, memoria total/tiempo/procesos/hilos. No hay busqueda de hiperparametros ni reintento automatico. Los errores del worker se suprimen para no filtrar filas/credenciales; revisar privadamente limites y entradas, no activar logs crudos.

Cada run conserva pipeline, calibrador, receta, predicciones y completed.json HMAC. En P2 el modelo evaluado es `calibrated.skops`, no el pipeline sin calibrar. Test se predice solo con features en memoria y queda reservado; no se leen sus etiquetas. Custodiar reservados/clave por separado del desarrollo cuando corresponda. HMAC no impide que el propietario de la clave manipule evidencia.

## 8. Seleccion, congelacion y prueba final

```powershell
& $pythonML -m scripts.ml.evaluate_models selection @estudioML --prediction runs/p2-logistic/selection-train_prevalence.json --prediction runs/p2-logistic/selection-logistic.json --prediction runs/p2-hgb/selection-hist_gradient_boosting.json --destination reports/p2-selection.json
if ($LASTEXITCODE -ne 0) { throw 'Evaluación incompleta.' }
```

Revisar privadamente reports/p2-selection.json: metricas, cobertura, incertidumbre, soporte por fuente y elegibilidad para congelar. No elegir por un promedio aislado. Guardar aprobacion de congelacion en approvals/congelacion-p2.txt. Ejemplo condicionado a que se justifique **logistic**:

```powershell
& $pythonML -m scripts.ml.evaluate_models freeze @estudioML --selection-report reports/p2-selection.json --candidate logistic --approval-reference approvals/congelacion-p2.txt --destination freezes/p2.json
if ($LASTEXITCODE -ne 0) { throw 'Candidato no apto para congelar.' }
& $pythonML -m scripts.ml.train_models release-test @estudioML --run runs/p2-logistic --freeze freezes/p2.json --destination released/p2
if ($LASTEXITCODE -ne 0) { throw 'Procedencia o artefactos no coinciden.' }
& $pythonML -m scripts.ml.evaluate_models test @estudioML --freeze freezes/p2.json --prediction released/p2/train_prevalence.json --prediction released/p2/logistic.json --destination reports/p2-test.json --open-test
if ($LASTEXITCODE -ne 0) { throw 'No borrar el recibo ni repetir la apertura.' }
& $pythonML -m scripts.ml.report_results --report reports/p2-test.json --destination reports/p2-estado-compartible.json
```

Si se elige HGB cambiar candidato/run/archivos consistentemente. La prueba reservada se abre **una sola vez**, con recibo previo a leer etiquetas; no borrar recibos para repetir. Cambios a partir de test requieren un estudio y test nuevos. P1 usa su propio estudio, candidato char_tfidf_logistic y referencia ml02_rules; sin calibracion P1 y sin comparar con los candidatos P2.

`report_results` genera solo un estado por allowlist, sin filas ni metricas/celdas pequenas. No sustituye los informes privados selection/test que contienen las metricas. Antes de compartir resultados, el custodio revisa agregados, muestras pequenas y posibilidad de inferencia; nunca enviar dataset, glosas, claves o pesos por defecto.

## 9. Que devolver y que NO queda activado

Devolver version de entrega/commit/entorno, fuentes/periodos, conteos/exclusiones revisados, estado cumple/no cumple/bloqueado por tarea, metricas aprobadas para compartir, incertidumbre y fallos saneados. P1: F1 macro y precision/recall por clase/cobertura. P2: Brier/calibracion y discriminacion frente a prevalencia, por fuente con soporte suficiente. Si no se entreno, decirlo expresamente.

Los skops quedan privados; este paquete **no carga** modelos serializados ni activa produccion. El registro ML del CRM y sus migraciones siguen fuera. HGB TreePredictor no es confiable por defecto en skops0.16; no autoaprobar tipos detectados para integrarlo. Despues de aceptar evidencia/modelos se prepara, en otra entrega, carga segura, inferencia operativa, permisos y piloto. Entrenar no autoriza reintentos de cobro, contactos o escrituras a proveedores.

La lectura PostgreSQL real y el entrenamiento/evaluacion cientifica con tus datos deben validarse en tu equipo. La evidencia de preparacion acompaña la entrega y distingue contratos, conexiones simuladas, empaquetado, instalacion offline y pruebas puras. Ninguna base o modelo real se utiliza para certificar el entrenamiento.
