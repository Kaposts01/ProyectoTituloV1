# Exportación ML de rechazos con privacidad (ML-PRIV-01 a ML-PRIV-03)

2026-12-09. `20261209_0086` está aplicada en `crm` (release `d28d09d`, con la clave HMAC cargada; el rol sigue `NOLOGIN`). `20261209_0087` (glosa normalizada, ML-PRIV-03) está aplicada en `crm` desde el 10/12 (release `8de04fd`, respaldo previo `crm_20261210_0809.dump`).

## Idea

El modelo ve los rechazos, pero nunca los datos personales. No lee tablas del CRM: lee una sola vista, `ml_export.rejection_events`, con un rol que solo tiene permiso sobre esa vista. Postgres ejecuta la vista con los permisos de su dueño, así que el rol obtiene las filas ya filtradas y seudonimizadas, sin poder abrir `core_payments`, `core_charges`, `payment_rejection_details`, `core_client_attributes` ni la clave.

```text
tablas del CRM (public) ──► vista ml_export.rejection_events ──► rol ml_export_reader ──► CSV de entrenamiento
       ▲ sin permiso               (dueño: crm)                     (solo SELECT a la vista)
clave HMAC (ml_export_private) ─┘  el rol no ve este esquema
```

## Qué entrega la vista

Una fila por rechazo de los cuatro canales:

| Columna | Qué es |
|---|---|
| `event_pseudo_id`, `episode_pseudo_id`, `subscription_pseudo_id`, `client_pseudo_id` | HMAC-SHA256 de ids internos con una clave que el modelo no tiene. Permiten agrupar intentos del mismo cobro o socio sin saber quién es. |
| `channel`, `source`, `evidence_origin` | Canal (`virtualpos`, `toku`, `payku`, `tch`), cuenta de origen y de dónde salió el rechazo (`payment`, `charge`, `detail`). |
| `rejection_code` | Código del proveedor (catálogo público, no personal). |
| `reason_hmac`, `has_reason` | HMAC de la glosa cruda (glosas iguales dan el mismo valor) y si había glosa. |
| `rejected_on`, `due_on`, `days_from_due` | Fechas al día (hora de Chile), no al segundo. |
| `amount_band`, `currency` | Monto por tramos: `0-4999`, `5000-9999`, `10000-19999`, `20000-49999`, `50000+`. |
| `attempt_number` | Número de intento dentro del mismo cobro (o suscripción si no hay cobro). |
| `outcome_observable`, `recovered_30d` | Si ya pasaron 30 días, y si hubo un pago cobrado por al menos el mismo monto en esos 30 días. Con la ventana abierta, `recovered_30d` es nulo. |
| `export_version` | `ml-export-v2` desde la 0087 (`ml-export-v1` antes). |
| `reason_template` | Desde la 0087: la glosa en minúsculas, sin tildes, con los correos como `<email>` y las cifras (montos, fechas, RUT, tarjetas) como `#`, cortada a 160 caracteres. **Solo sale si esa plantilla aparece en 10 clientes distintos o más**; si no, va nula. Es la entrada del modelo de texto P1. |
| `reason_suppressed` | Había glosa, pero se ocultó por ser poco común. |

**Nunca salen:** RUT, nombre, correo, teléfono, últimos 4 de la tarjeta, glosa cruda o poco común, ids externos de los proveedores, payloads ni atributos de cliente.

## Cómo une los canales sin contar dos veces

1. `core_payments` con `rejection_code`, `rejection_reason` o estado rechazado (los cuatro canales).
2. `core_charges.latest_rejection_*` cuando el rechazo no tiene pago enlazado (Payku y Toku a nivel de cobro).
3. `payment_rejection_details` solo si ese rechazo todavía no está en 1 ni en 2 (glosa capturada que el ETL no proyectó). Los marcadores sin código ni glosa no cuentan.

## La glosa normalizada (ML-PRIV-03)

La normalización quita lo que cambia de persona a persona en una glosa genérica (cifras y correos). El umbral de 10 clientes cubre lo que la normalización no detecta, como un nombre o una dirección: un texto propio de una persona no se repite en 10 socios distintos. Un evento sin cliente cuenta como un cliente propio.

Medición en `crm` del 09/12, solo lectura y solo conteos: de 94.761 rechazos con glosa salen 94.596 (99,8 %) como 42 plantillas distintas; 165 quedan ocultos. Las 42 son mensajes del banco o la pasarela («falta fondos», «excede monto máximo», «mandato dado de baja», «bloqueado hasta: #»); ninguna trae nombres, RUT ni fechas.

## La clave HMAC

- Vive en `ml_export_private.hmac_key` (una fila, mínimo 32 bytes). La migración no la trae.
- Se carga con `python -m scripts.ml.ml_export set-key` desde la variable de proceso `ML_EXPORT_HMAC_KEY` (hex). No se imprime nunca. `--rotate` la cambia (todos los seudónimos cambian).
- Sin clave, la vista devuelve cero filas: falla cerrado.

## El rol y el lector

- `ml_export_reader` nace `NOLOGIN`. Darle `LOGIN` y contraseña es un paso manual del operador, fuera del repositorio, con ficha.
- `app/ml/export_reader.py` se conecta con `ML_EXPORT_DATABASE_URL` (host, puerto y base configurables; nada fijo en el código) y, antes de leer, comprueba que el rol: no es superusuario ni salta RLS, no puede leer ninguna tabla de `public` ni la clave, y sí puede leer la vista. Si falla algo, no lee nada. Las transacciones son de solo lectura y las columnas se validan contra el contrato.
- `python -m scripts.ml.ml_export export --out <ruta fuera del repo>` escribe el CSV.

## Pruebas

`tests/test_ml_export_view.py` (Postgres, datos sintéticos, transacción revertida): el rol lee la vista y recibe «permission denied» en siete tablas, incluida la clave; los cuatro canales salen sin duplicar; ningún id externo, glosa ni RUT de prueba aparece en la salida; intentos y resultado a 30 días; seudónimos dependen de la clave; sin clave no hay filas; una glosa común a 12 clientes sale normalizada, sin cifras ni correos, y una con nombre en 3 clientes sale nula con `reason_suppressed`. Las migraciones se probaron con `downgrade -1` y `upgrade head`.

## Pasos para usarla de verdad (cada uno con ficha)

1. Respaldo de `crm` y `alembic upgrade head` (`20261209_0086` hecho el 09/12; `20261209_0087` hecho el 10/12).
2. Cargar la clave con `set-key` (hecho el 09/12).
3. Dar `LOGIN` y contraseña al rol `ml_export_reader` (manual).
4. Exportar a una carpeta fuera del repositorio y entrenar fuera del CRM (d279).
