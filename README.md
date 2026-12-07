# Auditoría de retiros ficticios

API local de retiros simulados. Permite iniciar sesión, solicitar un retiro y aprobarlo o rechazarlo, sin mover dinero. Cada escritura guarda su evento de auditoría en la misma transacción.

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
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1
```

Abrí <http://127.0.0.1:8000/health>: devuelve `200` con `{"status":"ok"}` si PostgreSQL responde, o `503` si no está disponible.

En <http://127.0.0.1:8000/docs>, pulsá **Authorize** e ingresá el usuario y la contraseña (dejá vacíos el ID y el secreto de cliente). También podés ejecutar `POST /auth/login` desde su formulario para ver la respuesta. El token de acceso vence a los 15 minutos.

Un formulario con campos obligatorios vacíos o faltantes devuelve `422`. Si las credenciales ingresadas no coinciden, la API devuelve `401`.

Para recorrer el flujo, usá **Logout** en **Authorize** y volvé a autorizarte al cambiar de cuenta:

1. Como `client_a`, enviá `{"amount_cents":10000}` a `POST /withdrawals` (10.000 centavos, es decir, ARS 100). Guardá el `id` de la respuesta `201` y consultalo con `GET /withdrawals/{id}`.
2. Como `client_b`, consultá el mismo `id`: devuelve `404`.
3. Como `operator`, listá los pendientes con `GET /withdrawals?status=pending` y enviá `{"decision":"approved"}` o `{"decision":"rejected"}` a `POST /withdrawals/{id}/decision`. Una segunda decisión sobre ese retiro devuelve `409`.

La cuenta `auditor` no puede operar retiros. Los eventos se guardan en PostgreSQL; la consulta de auditoría aún no está disponible en la API.

## Pruebas de integración

Con Compose en ejecución y las dependencias instaladas:

```powershell
$env:TEST_DATABASE_URL = 'postgresql://audit_local:audit_local@127.0.0.1:55432/postgres'
.\.venv\Scripts\python.exe -m pytest -q
```

El fixture solo acepta `127.0.0.1:55432/postgres` con usuario y contraseña, sin opciones adicionales. Si `PGHOSTADDR` o `PGSERVICE` están definidas, quitá esas variables antes de ejecutar las pruebas. El rol local necesita permiso para crear bases de datos. Cada prueba de integración crea una base `audit_test_*`, aplica el esquema y elimina únicamente esa base al terminar. Las pruebas no usan `audit_dev`.
