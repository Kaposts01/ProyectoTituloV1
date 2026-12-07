# Desarrollo ML completo: rama para clonar

Esta rama entrega **todo el desarrollo local de ML para que el socio lo revise, entrene con sus datos y adapte a su version mas avanzada del CRM**. No necesita un ZIP, archivos de otro equipo, Git LFS ni commits locales antiguos para acceder al codigo o usar las herramientas.

## Descargar

```powershell
git clone --single-branch --branch codex/ml-traspaso-completo-20261207 https://github.com/Kaposts01/ProyectoTituloV1.git SynkmetriX-ML
Set-Location SynkmetriX-ML
```

No mezclar esta rama directamente con master ni ejecutar el inicio habitual del CRM para probar ML. No necesita API, PostgreSQL, Docker, migraciones o configuracion .env para instalar y validar el nucleo.

## Que esta donde

| Ubicacion | Contenido |
|---|---|
| `app/ml/` | Nucleo completo: taxonomia, anotacion, dataset temporal, exportacion privada, evaluacion, pipelines, entrenamiento/calibracion/prediccion, recomendaciones, lotes, monitoreo y prospectivo. |
| `scripts/ml/` | Herramientas de entrenamiento, extractor revisable, protocolo/evaluacion, reportes, monitoreo y validadores. Imports no abren bases ni entrenan. |
| `app/services/ml_core_reader.py` | Proyeccion acotada del Core; no se ejecuta sin un llamador y conexion explicitos. |
| `ml-integration/integracion/archivos-nuevos/` | Fuentes completas de API, servicios de persistencia, modelos ORM, piloto frontend y contratos, con rutas de destino. Material para adaptar; no se monta automaticamente en el CRM. |
| `ml-integration/integracion/parches/` | Seis cambios ML selectivos de archivos existentes; no reemplazan config/router/RBAC/AppCore completos. |
| `ml-integration/integracion/pruebas/` | Pruebas completas como .reference, incluidas las que requieren PostgreSQL/API/piloto. No se descubren por defecto. |
| `ml-integration/integracion/migraciones-a-reconciliar/` | Migraciones originales y de master como referencias, no activas. No ejecutar sin reconciliar los historiales. |
| `ml-integration/historial/` | Contratos y decisiones historicas. No sustituyen esta guia; se omiten reportes/JSON QA y contexto de cobertura local. |
| `ml-integration/ENTREGA.json` | Inventario/hashes/procedencia de las fuentes; permanece verificable en Windows mediante .gitattributes. |

No se incluyen skills personales, datos reales, archivos de proveedores, .env privados, claves, entornos, wheels, snapshots, corridas o pesos entrenados. Las dependencias se descargan desde las versiones/hashes fijados. La version anterior para instalar sin internet sigue siendo una entrega alternativa, **no un requisito para este clon**.

## Instalar y comprobar sin base o entrenamiento

Entorno soportado para entrenamiento: **Windows AMD64 y CPython3.14**, ademas de Git. Usar un entorno nuevo, separado del CRM. Los locks de desarrollo incluyen el nucleo cientifico, driver de extraccion, auditor de solo lectura y Ruff, sin instalar FastAPI ni arrancar servicios.

```powershell
py -3.14 -m venv .local/env
$pythonML = '.\.local\env\Scripts\python.exe'
& $pythonML -m pip install --require-hashes -r requirements-ml-development.lock
if ($LASTEXITCODE -ne 0) { throw 'Instalacion incompleta: no continuar.' }
& $pythonML -m pip check
if ($LASTEXITCODE -ne 0) { throw 'Dependencias incompatibles.' }
& $pythonML -m scripts.ml.check_clone
if ($LASTEXITCODE -ne 0) { throw 'Fuentes incompletas o alteradas.' }
& $pythonML -m scripts.ml.check_clone --test
if ($LASTEXITCODE -ne 0) { throw 'Revisar pruebas puras antes de trabajar con datos.' }
& $pythonML -m ruff check app tests alembic scripts
```

`check_clone --test` usa una lista explicita de pruebas puras y `--noconftest`; no inicia el CRM, consulta bases, migra o ajusta estimadores reales. Usa conexiones/dobles sinteticos; las pruebas del limitador usan un proceso stdlib inofensivo. **No reemplazarlo por pytest sin filtros**, porque la suite normal del CRM tiene inicializadores de base. La CI especifica de esta rama aplica la misma validacion sin PostgreSQL; el job backend de CRM queda excluido solo para esta rama y los PR que parten de ella.

No ejecutar bootstrap_offline --init-git: el clon ya tiene historial. No instalar estas dependencias sobre el entorno del CRM operativo. Otros sistemas/arquitecturas necesitan revisar sus locks; no quitar hashes para forzar instalacion.

## Preparar datos y entrenar en el equipo del socio

1. Verificar codigo y revisar primero el SQL sin conectar:

```powershell
& $pythonML -m scripts.ml.extract_snapshot show-sql --task p1
& $pythonML -m scripts.ml.extract_snapshot show-sql --task p2
& $pythonML -m scripts.ml.train_models --help
```

2. Seguir desde **seccion3, Custodia privada**, de [la guia de entrenamiento](docs/planning/ml-offline/GUIA-SOCIO.md). Sus secciones1/2 describen el ZIP alternativo: para un clon se sustituyen por la instalacion anterior. Inicializar la clave privada una vez; datos y aprobaciones en .local/ml-private, nunca en Git.
3. El socio autoriza y ejecuta la lectura sobre su copia y rol dedicados. El extractor exige flag explicito, no acepta produccion/remotos ni infiere etiquetas/cobertura por estado actual. No se cambian fechas para aparentar disponibilidad pasada.
4. Revisar etiquetas independientes P1, primer rechazo y enlace pago-obligacion, importes netos e historia/cobertura P2. Exportar dataset, fijar cortes/criterios y ejecutar preflight.
5. Solo entonces ejecutar los comandos run con --execute/--allow-reviewed-real en su entorno. Comparar referencias, congelar candidato y abrir test reservado una vez. Los modelos no estan entrenados en esta rama y no se prometen metricas reales por pasar pruebas sinteticas.

## Integrar a su CRM sin perder sus avances

Leer la [guia de traspaso](docs/planning/ml-traspaso/LEEME-SOCIO.md), especialmente mapa ML01/15, orden de integracion, guardas sinteticas e historial de migraciones. Sus referencias a recibir un ZIP no son necesarias para esta distribucion por Git: el arbol ya esta en ml-integration.

Para comparar los archivos de **su CRM actual** sin modificarlos:

```powershell
& $pythonML -m scripts.ml.verify_full_handoff --package ml-integration --repo 'C:\RUTA\AL\CRM-DEL-SOCIO'
```

Codigo3 indica diferencias que requieren revision, no una orden de sobrescribir. Se usa master924ef9e como referencia conocida, no como afirmacion de que sea su ultimo avance. Nunca se lee .env, inicia una app o consulta una base al comparar archivos.

API/lotes/registro/piloto/prospectivo conservan limites sinteticos/_test y flags false. La inferencia real, carga segura del modelo aceptado, conexion operativa de ETL y reconciliacion de esquema siguen siendo adaptaciones pendientes; no se habilitan quitando guardas. No renumerar/reparentar migraciones aplicadas: scope_client_attributes ya tiene dos identificadores historicos distintos.

## Exportar fuentes otra vez, opcional

Desde un clon limpio puede reconstruirse un ZIP **de codigo** sin objetos Git antiguos ni artefactos locales:

```powershell
& $pythonML -m scripts.ml.build_full_handoff --destination .local/entregas/ml-fuentes.zip
```

El ZIP de entrenamiento con wheels es opcional; no se necesita para clonar, instalar, comparar o desarrollar. Para compartir resultados reales, revisar agregados/soporte/celdas pequenas antes de enviarlos; no publicar dataset, credenciales, glosas o pesos por defecto.
