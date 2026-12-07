# Auditoría de retiros — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Recorrer desde Swagger la creación, aprobación y auditoría de un retiro ficticio, con pruebas de aislamiento entre clientes contra PostgreSQL real.

**Architecture:** Una sola aplicación FastAPI. Psycopg ejecuta SQL parametrizado; el código de cada operación controla su propia transacción. Un esquema SQL versionado define las restricciones y los índices.

**Tech Stack:** Python 3.11+, FastAPI, Psycopg 3, PostgreSQL 17, Docker Compose, pytest, HTTPX, Argon2id y PyJWT.

## Global Constraints

- Los retiros son simulados: la API no mueve dinero ni solicita datos bancarios.
- No hay endpoints para registrar usuarios ni modificar roles.
- La configuración sensible se obtiene del entorno y no se registra en logs.
- El monto se expresa en centavos de ARS, con un entero positivo.
- El deploy bajo HTTPS con una base exclusiva de demo es el segundo hito; este plan termina con la demo local. La integración con LLMs queda fuera de esta primera versión.
- Diseño de referencia: [especificación](../specs/2026-12-06-auditoria-retiros-design.md).

---

## Mapa de archivos

| Archivo | Responsabilidad |
| --- | --- |
| `pyproject.toml`, `compose.yaml`, `.gitignore` | Dependencias, PostgreSQL local y exclusiones de Git. |
| `sql/001_initial.sql` | Esquema, claves, restricciones e índice de auditoría. |
| `app/db.py`, `app/main.py` | Conexión y composición de rutas. |
| `app/auth.py`, `scripts/seed_demo.py` | Login, autenticación, roles y alta de cuentas ficticias en local. |
| `app/withdrawals.py`, `app/audit.py` | Operaciones de retiro e historial. |
| `tests/conftest.py`, `tests/test_api.py` | Base PostgreSQL desechable y pruebas de negocio. |
| `README.md`, `sql/explain_audit.sql` | Recorrido de la demo y medición del índice. |

## Tarea 1: base local y esquema

**Archivos:** `pyproject.toml`, `.gitignore`, `compose.yaml`, `sql/001_initial.sql`, `app/__init__.py`, `app/db.py`, `app/main.py`, `tests/conftest.py`, `tests/test_api.py`.

**Contrato:** `app.main:app` expone `GET /health`; `app.db.connect() -> psycopg.Connection` usa `DATABASE_URL` y `dict_row`. El fixture `db` aplica el esquema a una base de prueba desechable y el fixture `client` apunta exclusivamente a esa base.

- [ ] Configurar PostgreSQL con la imagen `postgres:17`, bound a `127.0.0.1:55432`, base `audit_dev` y credenciales solo locales. Excluir `.env`, `.venv`, cachés y bytecode. Agregar `fastapi`, `uvicorn`, `psycopg[binary]`, `pyjwt`, `argon2-cffi`, `python-multipart` y un extra `test` con `pytest` y `httpx`.
- [ ] Escribir `test_database_health`: `assert client.get('/health').json() == {'status': 'ok'}`. Ejecutar `python -m pytest tests/test_api.py::test_database_health -q` antes de agregar la ruta; debe fallar.
- [ ] Crear `users(id bigint identity, username text unique, password_hash text, role text)`, `withdrawals(id bigint identity, owner_id bigint, amount_cents bigint, status text, created_at timestamptz)` y `audit_events(id bigint identity, actor_id bigint, withdrawal_id bigint, action text, previous_status text, new_status text, created_at timestamptz)`. Aplicar claves primarias y foráneas, `NOT NULL` salvo `previous_status` para creación, `CHECK (amount_cents > 0)`, listas cerradas para roles y estados, y consistencia entre acción y transición. Agregar `CREATE INDEX audit_events_actor_date_idx ON audit_events (actor_id, created_at DESC, id DESC);`.
- [ ] Implementar `/health` con `SELECT 1`. El fixture inicializa el esquema en una base de prueba de nombre aleatorio y la elimina al final; no ejecuta limpieza sobre `audit_dev`. Iniciar con `docker compose up -d --wait`; instalar con `python -m pip install -e '.[test]'` dentro del entorno virtual y verificar con `python -m pytest -q`.

## Tarea 2: autenticación y roles

**Archivos:** `app/auth.py`, `app/main.py`, `scripts/__init__.py`, `scripts/seed_demo.py`, `tests/conftest.py`, `tests/test_api.py`.

**Contrato:** `POST /auth/login` recibe formulario `username` y `password` y devuelve `{"access_token":"…","token_type":"bearer"}`. `current_user(token: str) -> Actor` devuelve `Actor(id: int, role: str)` y `require_role(*roles: str)` devuelve una dependencia de FastAPI que exige un rol permitido.

- [ ] Preparar fixtures para dos clientes, un operador y un auditor. Escribir pruebas que exijan `200` con credenciales válidas y `401` tanto para usuario inexistente como para clave incorrecta, con el mismo mensaje en ambos casos. Ejecutar `python -m pytest tests/test_api.py -k login -q` y verificar que fallen antes de implementar la ruta.
- [ ] Verificar hashes Argon2id y emitir JWT HS256 de 15 minutos con `sub` (ID como cadena) y `exp`. Usar una clave aleatoria de al menos 32 bytes en `JWT_SECRET`, sin valor por defecto. En la validación, fijar el algoritmo, exigir ambos campos y consultar el usuario por ID para leer el rol vigente. Devolver `401` con `WWW-Authenticate: Bearer` ante credenciales o tokens inválidos y `403` ante un rol no permitido.
- [ ] Agregar `python -m scripts.seed_demo` para crear las cuatro cuentas locales con contraseñas recibidas del entorno y guardadas únicamente como hashes. Ejecutar `python -m pytest -q`.

## Tarea 3: retiros y auditoría transaccional

**Archivos:** `app/withdrawals.py`, `app/main.py`, `tests/test_api.py`.

**Contrato:** `POST /withdrawals` toma `{"amount_cents":10000}` y responde `201` con `id`, `owner_id`, `amount_cents`, `status` y `created_at`. `GET /withdrawals/{id}` devuelve el mismo objeto; `GET /withdrawals?status=pending` lo lista para el operador. `POST /withdrawals/{id}/decision` recibe `{"decision":"approved"}` o `{"decision":"rejected"}` y devuelve el objeto actualizado.

- [ ] Escribir pruebas del flujo antes de implementar las rutas: sin token `401`; creación válida `201`; importe cero o cuerpo con `owner_id` `422`; dueño obtiene `200`; otro cliente obtiene `404`; auditor al decidir obtiene `403`; operador ve el pendiente, puede aprobarlo y una segunda decisión devuelve `409`. Ejecutar `python -m pytest tests/test_api.py -k withdrawal -q` y comprobar el fallo inicial.
- [ ] En la creación, tomar el propietario del token autenticado, prohibir campos adicionales y registrar `created` con `previous_status = NULL` y `new_status = 'pending'`. Para el detalle de un cliente, consultar con `WHERE id = %s AND owner_id = %s`. El operador consulta por ID o lista pendientes.
- [ ] Para la decisión, ejecutar dentro de una sola transacción `UPDATE withdrawals SET status = %s WHERE id = %s AND status = 'pending' RETURNING *` e insertar el evento `approved` o `rejected` con el operador autenticado. Si no hay fila actualizada, distinguir `404` (no existe) de `409` (ya resuelto). En ambas escrituras, no devolver una respuesta exitosa hasta que el bloque de conexión termine y confirme la transacción.
- [ ] Probar el rollback en PostgreSQL: en la base desechable, instalar un trigger de prueba que ejecute `RAISE EXCEPTION 'audit insert failed'` cuando `NEW.action = 'approved'`. Intentar aprobar usando un cliente de prueba con `raise_server_exceptions=False`, comprobar `500` y volver a consultar el retiro: debe seguir `pending` y conservar solo el evento de creación. Quitar el trigger en la limpieza del test. Ejecutar `python -m pytest -q`.

## Tarea 4: consulta de auditoría y demo reproducible

**Archivos:** `app/audit.py`, `app/main.py`, `tests/test_api.py`, `sql/explain_audit.sql`, `README.md`.

**Contrato:** `GET /audit-events?actor_id=2&start=2026-01-01T00:00:00Z&end=2027-01-01T00:00:00Z&limit=50&offset=0` devuelve una lista de eventos con `id`, `actor_id`, `withdrawal_id`, `action`, `previous_status`, `new_status` y `created_at`.

- [ ] Escribir pruebas que comprueben `403` para cliente y operador, y que el auditor pueda aislar la aprobación por actor, fecha y página. Usar los timestamps de los eventos creados por el test para verificar que `start` es inclusivo y `end` exclusivo. Ejecutar `python -m pytest tests/test_api.py -k audit -q` y comprobar el fallo inicial de las pruebas nuevas.
- [ ] Construir la consulta con predicados parametrizados según los filtros enviados: `actor_id = %s`, `created_at >= %s`, `created_at < %s`. Usar `ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s`; `limit` entre 1 y 100, `offset` no negativo y fechas con zona horaria. Devolver `422` si `start >= end`.
- [ ] En `sql/explain_audit.sql`, generar al menos 10.000 eventos ficticios repartidos entre 100 actores en una base local desechable y ejecutar `ANALYZE audit_events`. Medir antes y después de crear el índice con `EXPLAIN (ANALYZE, BUFFERS) SELECT id, created_at FROM audit_events WHERE actor_id = 42 AND created_at >= TIMESTAMPTZ '2026-01-01T00:00:00Z' ORDER BY created_at DESC, id DESC LIMIT 50;`. Registrar los planes observados en el README, sin asumir qué plan elegirá PostgreSQL.
- [ ] Documentar el arranque, el seed, `python -m uvicorn app.main:app --reload` y el recorrido de `/docs`: cliente A crea, cliente B recibe `404`, operador aprueba, auditor encuentra la decisión. Ejecutar `python -m pytest -q` y repetir el recorrido con las cuentas locales. El resultado de este hito se integra mediante un PR contra `main` cuando el usuario solicite publicarlo.
