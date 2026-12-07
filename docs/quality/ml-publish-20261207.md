# ML-PUBLISH-01: entrega clonable de desarrollo ML

Fecha: 2026-12-07. Rama: `codex/ml-traspaso-completo-20261207`.

## Alcance

Entrega autocontenida de fuentes, contratos, herramientas de entrenamiento/calibracion/prediccion y referencias de integracion. Guia principal: [ML-HANDOFF.md](../../ML-HANDOFF.md). La rama conserva la separacion entre nucleo ejecutable puro y cambios de CRM que el socio debe adaptar. No fusiona cambios a master ni habilita inferencia real, migraciones o acceso a proveedores.

`ml-integration/ENTREGA.json` inventaria 116 archivos con SHA-256. Las referencias incluyen servicios/API/ORM, piloto, pruebas y migraciones no autodetectables; seis parches acotan cambios de archivos compartidos. Se omiten el ZIP anidado, datos y reportes de QA. Las referencias a commits originales solo documentan procedencia: el exportador usa las fuentes versionadas de esta rama.

## Verificacion realizada

- Checkpoint de codigo probado: `9d20475`. 530 pruebas puras pasan tanto en el worktree como en un clon local nuevo sin objetos compartidos (`git clone --no-local --single-branch`). No se importa el arranque del CRM ni se usa su conftest.
- En el clon nuevo, el commit historico `f528bab0392bbc89e425f1ce0d0049a93442967a` no esta disponible. Aun asi, `scripts.ml.check_clone --test` verifica 38 fuentes ejecutables y pasa las 530 pruebas en 43,06 segundos.
- Entorno nuevo Windows AMD64 / CPython 3.14: 23 dependencias instaladas desde `requirements-ml-development.lock` con `--require-hashes`; `pip check` y Ruff completo (`app tests alembic scripts`) pasan.
- `scripts.ml.build_full_handoff --destination .local/source-only.zip` reconstruye 116 fuentes desde el clon, sin ZIP previo ni objetos Git historicos. Archivo generado de 344.532 bytes; el clon sigue limpio.
- `.gitattributes` preserva los bytes del inventario en Windows. Los espacios de contexto de los parches son datos del diff y se conservan. `git diff --check` pasa.
- Revisión de los nuevos objetos alcanzables respecto de la base conocida: sin skills personales, .local, entornos privados, datos de proveedores, snapshots, pesos, ZIP o wheels. Busqueda de patrones de credenciales sin hallazgos. Los 31 archivos personales inventariados conservan sus hashes en la copia original.
- API/ORM/Alembic y piloto activos del CRM permanecen sin cambios. El material completo para adaptarlos esta en `ml-integration`; no se aplica automaticamente.

## CI y limites

La CI ML de esta rama instala el lock en Windows y ejecuta las pruebas puras/Ruff, sin PostgreSQL ni entrenamiento. El job backend del CRM queda excluido solo en esta rama y los PR que parten de ella; el frontend conserva su validacion existente. Esta entrega no certifica la suite con base, las migraciones ni la inferencia operativa. El estado remoto de los checks debe verificarse despues del push; no se presupone verde.

No se consultaron ni modificaron bases, entrenaron o cargaron modelos reales, exportaron datos o modificaron archivos de skills. Las pruebas usan datos/dobles sinteticos; construir pipelines no ajusta estimadores.

## Pendiente para el socio

Revisar SQL, permisos/custodia privada, cobertura temporal y etiquetas con sus datos completos antes de extraer o entrenar. Ejecutar el protocolo de entrenamiento y evaluacion en su equipo. Reconciliar migraciones aplicadas sin renumerarlas y adaptar el loader seguro/inferencia real y las guardas sinteticas del CRM antes de uso operativo. No habilitar funciones retirando comprobaciones `_test` o flags.

## Publicacion

Publicada exclusivamente en [la rama de traspaso](https://github.com/Kaposts01/ProyectoTituloV1/tree/codex/ml-traspaso-completo-20261207). GitHub y git ls-remote confirmaron el primer checkpoint publicado `949181f3aead42b9a46b577e87fe0a23d9539282`. Master conserva `924ef9e4f33d0a24d57065d624ea9b1fb3f87753`. Los checks remoto pure-ml/frontend iniciaron y backend quedo skipped segun el alcance sin base; su resultado final se consulta en Actions. Este cierre documental agrega un commit posterior sobre la misma rama, sin modificar master.

## Ajuste detectado por GitHub Actions

El primer job ML del checkpoint a906fc2 obtuvo 529/530: fallo la comprobacion nativa de almacenamiento privado de un archivo en Windows Server con token elevado. Se ajusta solo la creacion exclusiva: asignar propietario usuario y DACL usuario/SYSTEM al archivo aun vacio, antes de escribir contenido. Los archivos existentes conservan la verificacion estricta; no se aceptan propietarios alternativos ni permisos amplios. Ante rechazo/timeout ACL se cierra y retira solo ese archivo nuevo. Tres casos de regresion comprueban el orden, la ausencia de datos ante fallo y la prohibicion de reemplazar archivos.

La CI de frontend heredada tambien fallo: 1555/1556 pruebas pasan; `virtualpos-client-ux.integration.test.tsx` espera foco en el h1 pero recibe body, y no llega a generar cobertura. El frontend de esta rama es identico a la base master924ef9e; no se cambian pantallas ni se oculta ese check en una entrega de ML. Su resultado posterior se consulta en Actions.

Una repeticion local con el basetemp anterior encontro permisos de limpieza del directorio de pytest. El ejecutor pasa a asignar un directorio temporal nuevo por invocacion: permite repetir QA sin borrar recursivamente fixtures privados de otro token/corrida y conserva diagnosticos. No se modifican datos, bases ni permisos de directorios ajenos a las pruebas.

Validacion del ajuste: 533 pruebas puras pasan en 64,20 segundos en directorio nuevo (un warning de cache pytest local, sin errores funcionales); Ruff pasa. Inventario y fuente ejecutable permanecen sincronizados. Se publica el ajuste sobre la misma rama para comprobarlo en Windows Server CI.
