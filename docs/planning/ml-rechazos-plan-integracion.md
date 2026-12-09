# Plan de integración del ML de rechazos (rama de traspaso de cabarca)

2026-12-09. Pedido del usuario: «integrar su rama reparando los problemas que dejamos». Revisión previa: `00-Sistema-Agentico/pedidos/2026-12-07_crm_rama_ml_cabarca/INFORME_RAMA_ML_CABARCA.md`.

## Respuestas a lo que pidió el usuario

1. **Catálogos que se pisan.** Sí, cada canal (VirtualPOS, Toku, Payku y TCH) tiene sus propios motivos, y eso está bien. El problema era otro: el PR #62 (taxonomía P1) y el PR #63 (catálogos) tenían **cada uno su propia tabla por código** para el mismo canal. Ahora el catálogo de `app/services` es la única fuente por canal y la taxonomía solo agrega la categoría encima (ML-CAT-01). Una prueba falla si un código del catálogo no tiene categoría o al revés. TCH no tiene catálogo de códigos (solo frases de borrador).
2. **Orden y fusión.** Primero el #62, después el rebase del #63 sobre `main` con CI completo, y después esta rama. Cada merge con ficha y confirmación.
3. **Documentación.** Actualizados `docs/tasks.md` §4.17, `PROJECT_STATE.md`, `rejection-provenance.md` (cambios de pantalla de Toku) y este plan.
4. **Ver los rechazos sin ver datos personales.** Vista `ml_export.rejection_events` y rol de solo lectura que solo ve esa vista ([diseño](../integrations/ml-export-privacidad.md)).

## Orden de integración

| Paso | Qué | Estado | Requiere |
|---|---|---|---|
| 1 | PR #62 → `main` (taxonomía P1) | Hecho 09/12 | — |
| 2 | PR #63 rebase sobre `main` + CI completo → `main` | Hecho 09/12 | — |
| 3 | Rama `feat/ml-integracion-privacidad` (ML-CAT-01, ML-PRIV-01, ML-PRIV-02) como PR a `main` | Hecho 09/12 (#65) | — |
| 4 | Aplicar `20261209_0086` en `crm`, cargar la clave, dar LOGIN al rol | 0086 y clave hechas 09/12 (release `d28d09d`); LOGIN pendiente | Confirmación en el chat |
| 4b | ML-PRIV-03: `20261209_0087`, glosa normalizada común (≥ 10 clientes) para P1 | Rama `feat/ml-export-glosa` | Confirmación en el chat para merge y aplicar |
| 5 | ML-INT-01 a 04 (abajo), un PR cada uno | Pendiente | Fichas al abrir cada PR |
| 6 | Entrenamiento fuera del CRM (d279) | Pendiente | Decisión del usuario |

Esta rama local ya contiene los commits del #62 y del #63 traídos con `cherry-pick` en ese orden. Si se hace merge del #62 y del #63 antes, se rehace sobre `main` y quedan solo los commits propios.

## Cambios visibles en pantalla

Solo Toku 1051, 2043 y 2044: antes mostraban la glosa del procesador y ahora el título del catálogo. La tabla está en [rejection-provenance.md](../integrations/rejection-provenance.md#cambios-visibles-en-pantalla-toku). Los textos «robada» (1011) y «no soportada» (2035) estaban en la descripción interna, que no se muestra en pantalla.

## Pendientes de la rama de traspaso (PR separados)

- **ML-INT-01. Migraciones 0082–0085 de la rama de traspaso:** chocan con nuestras `0082`–`0085`. Reescribirlas como `0088+` sobre `20261209_0087`, sin editar las históricas.
- **ML-INT-02. `scope_client_attributes` duplicado:** ya existe `20261118_0083`; la copia se descarta.
- **ML-INT-03. Permisos `ml.*`:** el parche de la rama los agrega a `PERMISSIONS` y `seed_permissions` se los da a admin, incluidos aprobar etiquetas y simular publicación. Hay que sembrarlos sin herencia automática y asignarlos explícitamente, con prueba.
- **ML-INT-04. CI:** la rama de traspaso desactiva el job `backend` para sí misma y sus PR. No se trae ese cambio.
- **Extractor de la rama de traspaso** (`app/ml/extraction.py`): leía `payment_rejection_details` (dejaba fuera Toku, Payku y TCH), con un usuario que puede leer todo y host/puerto fijos en `localhost:5433`. Lo reemplaza `app/ml/export_reader.py` (ML-PRIV-02). Al traer el resto del paquete de entrenamiento, sus consultas deben leer de la vista.
