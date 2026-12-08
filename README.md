# Auditoría de retiros ficticios

API local de retiros simulados. Permite iniciar sesión, solicitar un retiro, aprobarlo o rechazarlo y consultar el historial, sin mover dinero. Cada escritura guarda su evento de auditoría en la misma transacción.

## Arranque local

Requisitos: Python 3.11+ y Docker Compose. Desde la raíz, en PowerShell:

```powershell
python --version
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e '.[test]'
docker compose up -d --wait
$env:DATABASE_URL = 'postgresql://audit_local:audit_local@127.0.0.1:55432/audit_dev'
$env:JWT_SECRET = .\.venv\Scripts\python.exe -c 'import secrets; print(secrets.token_hex(32))'
```

Antes de crear el entorno, verificá que `python --version` indique 3.11 o superior. `JWT_SECRET` no tiene valor por defecto: configurá una clave aleatoria de al menos 32 bytes. Cambiarla invalida los tokens anteriores.

Compose publica PostgreSQL solo en `127.0.0.1:55432` e inicializa `audit_dev` con `sql/001_initial.sql` al crear el volumen por primera vez. Las credenciales del ejemplo son solo para desarrollo local. `docker compose down` detiene los servicios y conserva el volumen.

## Cuentas locales y Swagger

Con Compose en ejecución, desde la raíz y con `DATABASE_URL` configurada como arriba, ejecutá el seed antes de iniciar Uvicorn. Ingresá contraseñas exclusivas de esta demo; el bloque las solicita sin mostrarlas y las quita del entorno al terminar.

```powershell
$users = 'client_a', 'client_b', 'operator', 'auditor'
try {
    foreach ($user in $users) {
        $password = Read-Host "Contraseña para $user" -AsSecureString
        $credential = [pscredential]::new($user, $password)
        [Environment]::SetEnvironmentVariable("DEMO_$($user.ToUpperInvariant())_PASSWORD", $credential.GetNetworkCredential().Password)
    }
    .\.venv\Scripts\python.exe -m scripts.seed_demo
} finally {
    foreach ($user in $users) {
        Remove-Item "Env:DEMO_$($user.ToUpperInvariant())_PASSWORD" -ErrorAction SilentlyContinue
    }
    Remove-Variable password, credential -ErrorAction SilentlyContinue
}
```

Las cuentas `client_a` y `client_b` tienen rol `client`; `operator` y `auditor` tienen sus roles homónimos. El seed requiere las cuatro contraseñas, guarda hashes Argon2id e informa las cuentas creadas u omitidas. Si una cuenta ya existe, conserva su contraseña y su rol. El comando comprueba que `DATABASE_URL` apunte a `audit_dev` o a una base temporal `audit_test_*` en `127.0.0.1:55432`.

Cuando el seed termine correctamente, iniciá el servidor en la misma terminal:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --reload
```

Abrí <http://127.0.0.1:8000/health>: devuelve `200` con `{"status":"ok"}` si PostgreSQL responde, o `503` si no está disponible.

En <http://127.0.0.1:8000/docs>, pulsá **Authorize** e ingresá el usuario y la contraseña (dejá vacíos el ID y el secreto de cliente). También podés ejecutar `POST /auth/login` desde su formulario para ver la respuesta. El token de acceso vence a los 15 minutos.

Un formulario con campos obligatorios vacíos o faltantes devuelve `422`. Si las credenciales ingresadas no coinciden, la API devuelve `401`.

Para recorrer el flujo, abrí cada operación, pulsá **Try it out** y después **Execute**. Al cambiar de cuenta, usá **Logout** en **Authorize** y volvé a autorizarte:

1. Como `client_a`, enviá `{"amount_cents":10000}` a `POST /withdrawals` (10.000 centavos, es decir, ARS 100). Guardá el `id` de la respuesta `201` y consultalo con `GET /withdrawals/{id}`.
2. Como `client_b`, consultá el mismo `id`: devuelve `404`.
3. Como `operator`, ingresá `pending` en `status` en `GET /withdrawals` y verificá que aparezca el retiro. Enviá `{"decision":"approved"}` a `POST /withdrawals/{id}/decision` para ese `id`: devuelve `200` con `status: approved`. Una segunda decisión devuelve `409`. Si probás `GET /audit-events` con el operador o un cliente, devuelve `403`.
4. Como `auditor`, ejecutá `GET /audit-events` sin filtros y buscá el evento `approved` con el `withdrawal_id` guardado. Copiá su `actor_id` y su `created_at`. Volvé a consultar con ese `actor_id`, `start` igual a `created_at`, `limit=1` y `offset=0`: en este recorrido el primer resultado es la aprobación. Para comprobar el límite exclusivo, borrá `start` y usá el mismo `created_at` en `end`: esa aprobación ya no aparece.

La cuenta `auditor` no puede operar retiros. En `GET /audit-events`, los filtros `actor_id`, `start` (inclusivo) y `end` (exclusivo) son opcionales. Las fechas se ingresan en formato ISO 8601 con zona horaria (por ejemplo, `2026-12-07T12:00:00Z` o `2026-12-07T09:00:00-03:00`); si se indican ambos límites, `start` debe ser anterior a `end`. Los resultados se ordenan por `created_at DESC, id DESC`. `limit` acepta de 1 a 100 (por defecto 50) y `offset` empieza en 0 (por defecto 0); para avanzar, sumale el `limit` al `offset`. Los parámetros inválidos devuelven `422`.

Si se registran eventos entre dos consultas, el desplazamiento puede cambiar y provocar saltos o duplicados entre páginas.

## Pruebas de integración

Con Compose en ejecución y las dependencias instaladas:

```powershell
$env:TEST_DATABASE_URL = 'postgresql://audit_local:audit_local@127.0.0.1:55432/postgres'
.\.venv\Scripts\python.exe -m pytest -q
```

El fixture solo acepta `127.0.0.1:55432/postgres` con usuario y contraseña, sin opciones adicionales. Si `PGHOSTADDR` o `PGSERVICE` están definidas, quitá esas variables antes de ejecutar las pruebas. El rol local necesita permiso para crear bases de datos. Cada prueba de integración crea una base `audit_test_*`, aplica el esquema y elimina únicamente esa base al terminar. Las pruebas no usan `audit_dev`.

## Medición del índice de auditoría

Con Compose en ejecución, corré desde la raíz en PowerShell:

```powershell
Get-Content -Raw -LiteralPath '.\sql\explain_audit.sql' | docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U audit_local -d audit_dev
```

El script usa el esquema de `public.audit_events` sin leer sus filas. Crea una tabla temporal con 20.000 eventos ficticios (200 por cada uno de 100 actores), actualiza sus estadísticas con `ANALYZE` y ejecuta el mismo `EXPLAIN (ANALYZE, BUFFERS)` antes y después de crear el índice compuesto en la tabla temporal. La transacción termina con `ROLLBACK`; no modifica datos ni índices persistentes.

Resultado observado en PostgreSQL **17.12** (Docker Compose), para el actor `42`, desde `2026-01-01T00:00:00Z`, con `LIMIT 50`:

| | Plan observado | Buffers de ejecución | Planificación | Ejecución |
| --- | --- | --- | ---: | ---: |
| Sin índice compuesto | `Limit → Sort → Seq Scan`. El filtro aceptó 164 filas y descartó 19.836; `top-N heapsort` usó 28 kB. | `local hit=228` | 0,257 ms | 3,103 ms |
| Con índice compuesto | `Limit → Index Only Scan using audit_events_actor_date_idx`, sin `Sort`. Ambas condiciones se aplicaron en el índice; hubo 50 `Heap Fetches`. | `shared hit=3, local hit=50 read=2` | 0,230 ms | 0,137 ms |

Ambos planes devolvieron 50 filas. Esta medición corresponde a una consulta de dos columnas sobre datos sintéticos; el endpoint devuelve más columnas y PostgreSQL puede elegir otro plan según los filtros, las estadísticas y el volumen.
