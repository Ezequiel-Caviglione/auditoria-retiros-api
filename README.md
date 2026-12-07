# Auditoría de retiros ficticios

Base local para una API de retiros simulados. Esta entrega expone `GET /health`.

## Arranque local

Requisitos: Python 3.11+ y Docker Compose. Desde la raíz, en PowerShell:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e '.[test]'
docker compose up -d --wait
$env:DATABASE_URL = 'postgresql://audit_local:audit_local@127.0.0.1:55432/audit_dev'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1
```

Abrí <http://127.0.0.1:8000/health>: devuelve `200` con `{"status":"ok"}` si PostgreSQL responde, o `503` si no está disponible. Compose publica PostgreSQL solo en `127.0.0.1:55432` e inicializa `audit_dev` con `sql/001_initial.sql` al crear el volumen por primera vez. Las credenciales del ejemplo son solo para desarrollo local. `docker compose down` detiene los servicios y conserva el volumen.

## Pruebas de integración

Con Compose en ejecución y las dependencias instaladas:

```powershell
$env:TEST_DATABASE_URL = 'postgresql://audit_local:audit_local@127.0.0.1:55432/postgres'
.\.venv\Scripts\python.exe -m pytest -q
```

El fixture solo acepta `127.0.0.1:55432/postgres` con usuario y contraseña, sin opciones adicionales. Si `PGHOSTADDR` o `PGSERVICE` están definidas, quitá esas variables antes de ejecutar las pruebas. El rol local necesita permiso para crear bases de datos. Cada prueba de integración crea una base `audit_test_*`, aplica el esquema y elimina únicamente esa base al terminar. Las pruebas no usan `audit_dev`.
