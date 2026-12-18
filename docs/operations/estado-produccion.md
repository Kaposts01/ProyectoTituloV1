# Estado de producción y cómo retomar (actualizado el 2026-12-18)

Documento operativo para retomar el trabajo. La fuente de verdad del plan sigue siendo `docs/tasks.md`; esta página
resume cómo corre producción hoy y qué trampas conocidas hay. Sin secretos: solo nombres de variables.

## Cierre de la primera entrega (2026-12-18)

La primera parte del CRM quedó entregada. La sesión de trabajo se cerró con todo el código en `master` y el plan al
día; las mejoras futuras están en `docs/tasks.md` §4.12 (HOR-05 a HOR-08). Últimas entregas: ficha del socio con
teléfono y correo (PR #84 y #85), estado secundario visible en Suscripciones, Recuperador con la misma disposición en
los cuatro canales y procesos programados en filas compactas.

## Servicios

| Servicio | Puerto | Cómo corre | Base |
|---|---|---|---|
| Backend de producción | 8000 | `.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000 --reload` desde el checkout principal (`master`) | `crm` |
| Frontend de producción | 5173 | Build estático servido con `vite preview` (proxy `/api` al 8000); ver «Levantar tras un reinicio» | — |
| Backend sandbox | 8001 | `scripts\run_sandbox_backend.ps1` (`APP_ENV=sandbox`) | `crm_sandbox` |
| Frontend sandbox | 5174 | Vite (proxy `/api` al 8001) | — |
| PostgreSQL | 5433 | `crm_projectotitulo-postgres-1` (`compose.yaml`), publicado **solo** en `127.0.0.1` y `[::1]` (d221) | `crm`, `crm_sandbox`, `crm_test` |

`PRODUCTION_APP_URL` es `http://localhost:5173`. Desde otros equipos de la red privada de Tailscale el CRM se abre en
`https://pc-home.tailc30199.ts.net` (Tailscale Serve reenvía al 5173). No hay URL pública.

## Levantar tras un reinicio

En este orden, cada uno en su propia ventana de PowerShell:

1. Docker Desktop abierto y la base arriba: `docker compose up -d postgres` desde el checkout principal.
2. Backend: el comando de la tabla, desde el checkout principal. Comprobar `http://127.0.0.1:8000/health` (200).
3. Frontend, desde `frontend`:

   ```powershell
   npm run build
   $env:VITE_ALLOWED_HOSTS = 'pc-home.tailc30199.ts.net'; npx vite preview --port 5173 --strictPort
   ```

   Sin `VITE_ALLOWED_HOSTS`, Vite responde «Blocked request» a quien entra por Tailscale; localhost sigue funcionando.
4. Tailscale: la aplicación abierta y conectada. Revisar `tailscale serve status`: si dice «No serve config» (pasó el
   18/12 tras reiniciarse Tailscale), volver a publicar el 5173 solo dentro de la red privada, sin Funnel:

   ```powershell
   tailscale serve --bg --https=443 http://127.0.0.1:5173
   ```

## Publicar un cambio

1. PR de la rama a `main`, CI en verde, merge; luego PR `main` → `master` («Release: …»), CI en verde, merge.
2. Antes de actualizar el checkout principal, comprobar que no hay corridas abiertas (`sync_runs` y `etl_runs` sin
   `running`): `--reload` reinicia el 8000 y una sincronización en curso quedaría marcada como fallida.
3. En el checkout principal: `git fetch` y `git merge --ff-only origin/master`; con migraciones, detener el 8000 antes.
4. `npm run build` en `frontend`, detener el 5173 y volver a levantarlo con el comando de arriba.
5. Verificar que localhost y la dirección de Tailscale sirven el mismo `assets/index-*.js` y que `/health` da 200.

## Trabajo abierto al cierre

| PR / ficha | Qué es | Condición |
|---|---|---|
| PR #58 (`perf/web-vitals`) | Core Web Vitals del frontend (PERF-03) | En conflicto con `master`; se retoma con HOR-06 (LCP bajo 2,5 s) |
| `codex/ml-traspaso-completo-20261207` | Rama de traspaso del modelo ML del socio | En GitHub; el worktree `crm-wt-ml-benchmark` guarda archivos privados del modelo en `.local` (no se comparten ni se borran sin el usuario) |
| d289 (a) | Etiquetar con el equipo para el benchmark ML (HOR-05) | La copia `crm_qa_socio` y el rol `ml_qa_lector` (vence el 20/12) siguen activos; quitarlos o renovarlos lo decide el usuario |
| USR-12 | Rotar `AUTH_JWT_SECRET` | Acción del usuario |

## Trampas conocidas

- **Login seguro (CRM-16A):** 20 fallos de login desde una misma IP la bloquean, y todo el uso local sale de
  `127.0.0.1`. Al probar, no repetir logins fallidos. Los contadores viven en memoria: reiniciar el 8000 los limpia.
- **`--reload` y merges:** un `git pull` en el checkout principal recarga el 8000 en caliente. Con migraciones,
  detener el 8000 **antes** del pull. Al detenerlo, matar el árbol (`taskkill /PID <ventana> /T /F`) y comprobar con
  `/health` y `Get-NetTCPConnection -LocalPort 8000`: un proceso hijo huérfano puede seguir atendiendo.
- **El `.env` no se recarga con `--reload`:** cada cambio exige reiniciar el 8000.
- **`localhost` y IPv6:** `DATABASE_URL` usa `localhost` y psycopg prueba `::1` primero; si Postgres no publica
  `[::1]`, la conexión queda colgada sin timeout (el backend no arranca y no da error).
- **Scripts fuera de la app:** `app/models/__init__.py` registra todos los modelos al importarse (PR #42); si vuelve
  un `NoReferencedTableError`, revisar eso antes de tocar el script.
- **PowerShell:** usar `$env:X = $null` para quitar variables (`Remove-Item Env:` está bloqueado en las sesiones de
  Claude) y `| Out-File -Encoding utf8` para logs (`*>` escribe UTF-16).
- **pytest local:** pasar `--basetemp` a una carpeta propia; `AppData\Local\Temp\pytest-of-Usuario` da Acceso denegado.
- **Reportes de Toku:** 9 de los 16 archivos de `Reportes-Canales\Toku` son de tipos no soportados y el script los
  informa como error; es esperado. El cargador aplica «el más nuevo gana» por fila.
