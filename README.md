# Auditoría de retiros ficticios

API local de retiros simulados. Esta entrega expone `GET /health` y `POST /auth/login`.

## Arranque local

Requisitos: Python 3.11+ y Docker Compose. Desde la raíz, en PowerShell:

```powershell
python --version
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e '.[test]'
docker compose up -d --wait
$env:DATABASE_URL = 'postgresql://audit_local:audit_local@127.0.0.1:55432/audit_dev'
$env:JWT_SECRET = .\.venv\Scripts\python.exe -c 'import secrets; print(secrets.token_hex(32))'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1
```

Antes de crear el entorno, verificá que `python --version` indique 3.11 o superior. `JWT_SECRET` no tiene valor por defecto: configurá una clave aleatoria de al menos 32 bytes. Cambiarla invalida los tokens anteriores.

Abrí <http://127.0.0.1:8000/health>: devuelve `200` con `{"status":"ok"}` si PostgreSQL responde, o `503` si no está disponible. Compose publica PostgreSQL solo en `127.0.0.1:55432` e inicializa `audit_dev` con `sql/001_initial.sql` al crear el volumen por primera vez. Las credenciales del ejemplo son solo para desarrollo local. `docker compose down` detiene los servicios y conserva el volumen.

## Cuentas locales y Swagger

Con Compose en ejecución, desde la raíz y con `DATABASE_URL` configurada como arriba, ejecutá el seed una vez. Ingresá contraseñas exclusivas de esta demo; el bloque las solicita sin mostrarlas y las quita del entorno al terminar.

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

En <http://127.0.0.1:8000/docs>, pulsá **Authorize** e ingresá el usuario y la contraseña (dejá vacíos el ID y el secreto de cliente). También podés ejecutar `POST /auth/login` desde su formulario para ver la respuesta. El token de acceso vence a los 15 minutos.

Un formulario con campos obligatorios vacíos o faltantes devuelve `422`. Si las credenciales ingresadas no coinciden, la API devuelve `401`.

## Pruebas de integración

Con Compose en ejecución y las dependencias instaladas:

```powershell
$env:TEST_DATABASE_URL = 'postgresql://audit_local:audit_local@127.0.0.1:55432/postgres'
.\.venv\Scripts\python.exe -m pytest -q
```

El fixture solo acepta `127.0.0.1:55432/postgres` con usuario y contraseña, sin opciones adicionales. Si `PGHOSTADDR` o `PGSERVICE` están definidas, quitá esas variables antes de ejecutar las pruebas. El rol local necesita permiso para crear bases de datos. Cada prueba de integración crea una base `audit_test_*`, aplica el esquema y elimina únicamente esa base al terminar. Las pruebas no usan `audit_dev`.
