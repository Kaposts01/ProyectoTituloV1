# ML-15: ejecutor offline para el entorno del socio

Estado 2026-11-30: implementado localmente, sin entrenamiento, calibracion o inferencia de estimadores reales aqui. Pruebas con dobles inertes; validacion cientifica y de datos reales pendiente del socio. No cambia base, migraciones, API, proveedores o activacion.

## Alcance y limites

- P1: TF-IDF de caracteres + regresion logistica frente a reglas ML-02. Devuelve clase o abstencion de la referencia; no presenta confianza calibrada.
- P2: regresion logistica e HistGradientBoosting frente a prevalencia de entrenamiento. Calibracion sigmoid separada, modelo base congelado; probabilidad de clase `1`, no de la primera columna arbitraria.
- Vocabulario, codificacion, imputacion y escalas se ajustan solo en train. Calibracion P2 solo en calibration. Ni seleccion ni test aportan etiquetas al ejecutor.
- Predice features de seleccion y test en el mismo proceso ya ajustado. Guarda test como `reserved-*.json` privado: **no son etiquetas abiertas ni resultados de evaluacion**. Solo se liberan las predicciones del candidato congelado y su referencia; ML-07 sigue registrando la apertura unica antes de leer etiquetas de test.
- Serializa a skops y conserva hashes; **no implementa carga de modelos serializados ni inferencia operativa sobre nuevos datos**. No activa el Recuperador ni exporta filas a Git.

La calibracion de un estimador congelado exige datos disjuntos, segun [scikit-learn](https://scikit-learn.org/stable/modules/generated/sklearn.calibration.CalibratedClassifierCV.html). No se vuelve a ajustar el pipeline con train+calibration.

## Preparacion previa

1. Resolver viabilidad, privacidad, etiquetado humano P1, enlace por obligacion y madurez temporal P2. Completar el extractor SQL auditado hacia snapshot ML-04: **sigue pendiente**.
2. Confirmar cambios del proyecto en una rama limpia, sin skills, datos o claves. Esta entrega aun local debe transferirse por un medio autorizado antes de que el socio pueda usarla; no esta publicada automaticamente.
3. Usar Windows AMD64, CPython 3.14 y entorno cientifico separado del CRM. Instalar `requirements-ml.lock` con hashes segun ML-08; no modificar locks para superar un error.
4. Exportar paquete `reviewed-real` ML-05 y preparar plan temporal ML-06 apto, criterios ML-07 acordados y aprobacion privada. No cambiar `purpose` de un paquete sintetico.
5. Todas las rutas siguientes son relativas a `.local/ml-private`, salvo el ejecutable Python. El directorio conserva ACL privadas, rechazo de enlaces y escritura exclusiva. No imprimir claves, predicciones o glosas.

## Comandos PowerShell

Desde la raiz del repositorio, usando el entorno cientifico preparado. El ejemplo usa `.local/ml08-env`; sustituir solo si se creo otro entorno privado conforme al lock. Los nombres de destino deben ser nuevos. Ejecutar cada bloque solo tras revisar el anterior.

```powershell
$pythonML = '.\.local\ml08-env\Scripts\python.exe'
$estudioML = @('--bundle','exports/estudio-p2','--plan','plans/estudio-p2.json','--protocol','protocols/estudio-p2.json','--criteria','criteria/estudio-p2.json')
& $pythonML -m scripts.ml.train_models --help
& $pythonML -m scripts.ml.train_models preflight @estudioML --candidate logistic
if ($LASTEXITCODE -ne 0) { throw 'Preflight rechazado: revisar contrato y soporte.' }
```

`preflight` autentica paquete/plan, comprueba variables y soporte de train/calibration; no importa sklearn ni ajusta modelos. Informa versiones instaladas; el control estricto del entorno se exige al ejecutar. No certifica calidad estadistica, enlaces reales o anonimato.

Si aun no existen criterios, usar `evaluate_models init-criteria` con el plan y destino privado nuevo. Revisar clases, minimos, incertidumbre y regla de comparacion; no dejar campos vacios. Guardar el acuerdo humano previo en `approvals/entrenamiento-p2.txt` mediante un flujo privado. El ejecutor exige contenido no vacio y conserva su hash; no puede comprobar por si solo la autoridad de quien lo redacto.

**Estos dos comandos si entrenan y calibran, exclusivamente en el entorno autorizado del socio:**

```powershell
& $pythonML -m scripts.ml.train_models run @estudioML --candidate logistic --destination runs/p2-logistic --approval-reference approvals/entrenamiento-p2.txt --execute --allow-reviewed-real
if ($LASTEXITCODE -ne 0) { throw 'Intento incompleto: detenerse y revisar; no borrar evidencia.' }
& $pythonML -m scripts.ml.train_models run @estudioML --candidate hist_gradient_boosting --destination runs/p2-hgb --approval-reference approvals/entrenamiento-p2.txt --execute --allow-reviewed-real
if ($LASTEXITCODE -ne 0) { throw 'Intento incompleto: detenerse y revisar.' }
& $pythonML -m scripts.ml.train_models verify @estudioML --run runs/p2-logistic
if ($LASTEXITCODE -ne 0) { throw 'Integridad no verificada.' }
```

Cada run produce pipeline base, predictor calibrado P2, receta, referencia, predicciones de seleccion/reservadas y `completed.json` HMAC escrito al final. Una carpeta parcial no es una ejecucion apta. No se sobrescribe ni elimina evidencia. La referencia P2 es identica entre candidatos del mismo estudio/codigo/entorno.

```powershell
& $pythonML -m scripts.ml.evaluate_models selection @estudioML --prediction runs/p2-logistic/selection-train_prevalence.json --prediction runs/p2-logistic/selection-logistic.json --prediction runs/p2-hgb/selection-hist_gradient_boosting.json --destination reports/p2-selection.json
if ($LASTEXITCODE -ne 0) { throw 'Evaluacion de seleccion incompleta.' }
```

Revisar elegibilidad, cobertura, incertidumbre y resultados por canal; no elegir automaticamente por una metrica. El ejemplo siguiente supone que se justifico **logistic**; si se elige HGB, cambiar candidato y run de forma consistente. Guardar aprobacion privada especifica de congelacion.

```powershell
& $pythonML -m scripts.ml.evaluate_models freeze @estudioML --selection-report reports/p2-selection.json --candidate logistic --approval-reference approvals/congelacion-p2.txt --destination freezes/p2.json
if ($LASTEXITCODE -ne 0) { throw 'Congelacion rechazada.' }
& $pythonML -m scripts.ml.train_models release-test @estudioML --run runs/p2-logistic --freeze freezes/p2.json --destination released/p2
if ($LASTEXITCODE -ne 0) { throw 'Predicciones no corresponden al candidato congelado.' }
& $pythonML -m scripts.ml.evaluate_models test @estudioML --freeze freezes/p2.json --prediction released/p2/train_prevalence.json --prediction released/p2/logistic.json --destination reports/p2-test.json --open-test
if ($LASTEXITCODE -ne 0) { throw 'Test incompleto: conservar recibo, no repetir ni borrarlo.' }
```

Para P1 preparar otro estudio/criterios/acuerdo, usar candidato `char_tfidf_logistic` y referencia `ml02_rules`; omitir HGB/logistic y cambiar archivos de prediccion. No calibrar P1 ni mezclar particiones/tareas. Codigo 0 significa comando completado, no aprobacion para produccion.

## Recursos, custodia y reproducibilidad

El plan predeclara semilla, max_trials, max_fit_seconds, max_memory_mb y max_threads. Cada candidato aprendido consume una reserva exclusiva por plan antes del proceso; los fallos tambien cuentan. No se hacen busquedas de hiperparametros ni reintentos automaticos. Para mas intentos se requiere revisar el protocolo, conservando el historial y sin reutilizar test ya inspeccionado.

El padre abre la compuerta del worker despues de asignarlo a un Job Object Windows: memoria comprometida conjunta, cierre mata el job, maximo 8 procesos incluyendo redirector Python/Git/verificacion de ACL. El limite temporal abarca **todo el worker**, mas estricto que solo fit. BLAS/OpenMP se limita por entorno y threadpoolctl; estimadores sin multiprocesamiento. Falla cerrado si no se pueden aplicar limites. No es una frontera de seguridad para codigo hostil. [Contrato Windows](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_extended_limit_information).

El valor de ejemplo ML-06 de 60 segundos/1024 MB puede ser insuficiente para ACL, importaciones y datos completos. Dimensionar **antes de congelar el plan**, sin mirar test. Timeout/memoria dejan intento consumido y carpeta incompleta; revisar agregados y limites, sin registrar filas privadas en errores. Salida del worker suprimida para no filtrar datos de excepciones cientificas.

HMAC autentica archivos bajo custodia de la clave, no demuestra honestidad del propietario. El custodio puede leer los reservados o cambiar archivos/clave: mantener test y clave con responsable independiente cuando sea necesario. Reservados no se usan para elegir candidato, umbral, variables o hiperparametros. Cambiar codigo, revision o entorno exige revisar procedencia; release-test rechaza diferencias.

## Registro y lo que falta

ML-08 no se ejecuta automaticamente: requiere preparar y revisar su manifiesto con los hashes reales de ML-15 y evidencia ML-07. `model_file` identifica los bytes del predictor evaluado: P2 usa `calibrated.skops` (calibrador completo con pipeline congelado incluido), P1 usa `pipeline.skops`. `model_sha256` corresponde a ese archivo; `pipeline_sha256` al pipeline base ajustado. En P2 `calibrator_sha256` identifica el mismo predictor calibrado completo, no unos parametros sueltos. La receta tiene su hash propio en el inventario. No registrar el pipeline P2 sin calibrar como si fuera el predictor evaluado.

El registro conserva sus controles, sin confiar automaticamente en tipos detectados. En skops 0.16 el tipo TreePredictor de HGB no es confiable por defecto; su registro/carga sigue bloqueado hasta revision especifica. Entrenarlo y evaluar sus predicciones en memoria no autoriza cargarlo posteriormente. [Cambio de seguridad de skops](https://skops.readthedocs.io/en/stable/changes.html).

Pendientes del socio: ejecucion real de extremo a extremo, suficiencia por clase/canal, calibracion numerica, tiempos/memoria y reproducibilidad en su equipo. Pendientes de integracion: extractor temporal auditado, aceptacion humana/ADR-002, cargador seguro e inferencia operativa, piloto real y captura prospectiva. Sin migraciones para ML-15; los conflictos de migracion del otro checkout se revisan por separado sin tocar su base.

Validacion local: pruebas con datos sinteticos y dobles que no aprenden; pruebas Windows del gate/timeout con procesos stdlib inofensivos. No se ha ejecutado fit/calibrate/predict de sklearn, cargado modelos ni usado datos reales. Ver estado y recuentos en `docs/tasks.md`.
