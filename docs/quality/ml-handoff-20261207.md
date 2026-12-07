# ML-HANDOFF-01: traspaso completo del desarrollo al socio

Fecha: 2026-12-07. Rama local `codex/ml-traspaso-completo-20261207`, desde la rama offline. No se instalan componentes de integracion en el CRM de esta copia: se entregan para revision/adaptacion al sistema del socio.

## Entrega final

- `.local/entregas/ML-COMPLETO-20261207/synkmetrix-ml-desarrollo-completo-20261207.zip` en la copia original, mas .sha256 y LEEME-SOCIO.md.
- **119 archivos mas ENTREGA.json**, 65.866.796 bytes.
- SHA256: `8bd961c66db47f7b10be098fd298175496fb06dfeacbb185fdfc31e89d39c24e`.
- Constructor versionado `d14ded4f55ac3f8bb2246b5d93f574cadeaf5356`. [Metadatos](assets/ml-handoff-20261207/release.json).
- Incluye, sin modificar, el ZIP de entrenamiento ya verificado, hash `050577e2abb7536e3be3ffc9612c9f02e522e85557d264179fe361e7e8361de8`. El destinatario recibe una sola entrega completa; no necesita pedir el ZIP anterior por separado.

## Alcance completo y control de versiones

Fuentes ML01/15 originales en f528bab y revisiones puras/offline en79a3b5b; para archivos comunes prevalece esta ultima, registrada por archivo. Referencia de integracion master924ef9e. Se incluyen todos los modulos app/ml y scripts/ml de esas fuentes, modelos/servicios SQL y API nuevos, piloto frontend, pruebas ML/piloto y contratos historicos. El auditor ML01 va como codigo; su informe/JSON QA local se excluyen.

Archivos existentes se entregan como seis parches ML, no versiones completas antiguas de config/router/RBAC/metadata/AppCore/GeneralRecoveryPage. No se reemplazan reglas del equipo, autenticacion Google, reportes, identidades o UX avanzada. Las pruebas PG/API/piloto y migraciones tienen extension .reference para evitar autodeteccion/aplicacion accidental; sus bytes y nombres de destino se preservan en el manifiesto.

El paquete no es un instalador del CRM. No contiene .env reales, claves, datos/snapshots, resultados privados, modelos entrenados, skills o historia Git. El verificador solo lee archivos de codigo/plantillas previstos, rechaza .env y enlaces, imprime estado de comparacion sin contenido de archivos y no aplica cambios. La guia separa entrenamiento, adaptacion, reconciliacion de esquema y futura inferencia real.

## Validacion de este traspaso

| Comprobacion | Evidencia |
|---|---|
| Constructor/verificador | **12 pruebas** pasan: alcance, precedencia offline, ausencia de reemplazos compartidos, referencias de migracion/tests, rechazo de rutas sensibles/alteracion, diferencia de destino sin modificar y determinismo. |
| Nucleo completo compuesto para validar | **514 pruebas puras** pasan con lista explicita y --noconftest; no se incluyen pruebas PG/API que importen/inicien el CRM. |
| Parches sobre master fijado | Los seis aplican textualmente en orden, primero git apply --check y luego solo sobre copias de archivos dentro de .local. [Resultado](assets/ml-handoff-20261207/patches-reference.json). |
| Comparador de destino | exit0 contra una proyeccion de archivos de master; caso de una version mas avanzada cubierto por prueba, retorna review-required sin sobrescribir. No se inspecciono la computadora del socio. |
| Sintaxis | 79 referencias Python compiladas sin importar/ejecutar, 5archivos TS/TSX transpileModule sin ejecucion; no es chequeo completo de tipos/build del CRM integrado. |
| Calidad/documentacion | Ruff completo de la rama sin errores; dos bloques PowerShell del runbook parseados sin ejecutar operaciones. |
| ZIP final | Inventario exacto/hashes y verificador desde el ZIP extraido pasan; hash interno de entrenamiento identico al original verificado. |
| Privacidad/alcance | Sin skills personales (31 entradas locales sin cambios), datos, env reales o informes/JSON/logs de QA. Ningun archivo activo de Alembic/ORM/API del master se modifica para esta entrega. |

La referencia completa de pruebas se preparo copiando explicitamente solo los modulos/pruebas necesarios, mas los catalogos/dependencias de codigo de master. Se ejecutaron pruebas de contratos y conexiones falsas, no lecturas de bases. Los parches de metadata se aplicaron a texto en una carpeta de comprobacion; no se importo Alembic/env.py ni se inicializo una app.

## Limites que se entregan explicitamente

1. No hay pesos entrenados ni metricas reales. El socio ejecuta el estudio con sus datos completos y verifica etiquetas, vinculos, privacidad, temporalidad y cobertura.
2. API/lotes/piloto/registro/prospectivo mantienen sus guardas sinteticas/_test y banderas false. La carga segura de modelos, inferencia real, activacion, conexion operativa de ETL y captura prospectiva no estan resueltas por cambiar flags. La guia enumera esos puentes pendientes para que los adapte a su sistema.
3. Persistencia conserva referencia a la cadena local diferente; scope_client_attributes duplica semanticamente la operacion ya presente en master con otro ID/padre. No se reparenta/renumera ninguna migracion aplicada ni se entrega un merge de heads como solucion automatica. Debe decidirse por entorno con evidencia del esquema/revisiones y pruebas descartables.
4. Los documentos de noviembre son historia, no instrucciones vigentes para su entorno. README actual y la guia dentro del ZIP offline tienen precedencia operativa para esta entrega.
5. Aplicabilidad textual, sintaxis y pruebas puras no certifican el despliegue ni la compatibilidad funcional de su version mas avanzada. No se consultaron bases ni se entrenaron/cargaron modelos; no hubo push/PR/envios a terceros.

## Como usar la entrega

Seguir [LEEME-SOCIO](../planning/ml-traspaso/LEEME-SOCIO.md): verificar integridad, comparar su codigo en lectura, entrenar de forma independiente con su custodia de datos y revisar los componentes nuevos/parches por etapa. No copiar todo el arbol o ejecutar pytest/migraciones sobre datos reales. El ZIP completo es el material de transferencia; esta rama conserva el constructor y contexto, no monta automaticamente la API del paquete.
