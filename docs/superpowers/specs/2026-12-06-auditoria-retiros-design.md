# API de auditoría de retiros ficticios

## Objetivo

Construir una API REST en Python con FastAPI y PostgreSQL que permita demostrar autenticación, permisos por rol y por recurso, y auditoría transaccional. La demo se podrá recorrer desde Swagger con dos clientes, un operador y un auditor. Los retiros son simulados: la API no mueve dinero ni solicita datos bancarios.

## Flujo y permisos

| Operación | Permiso |
| --- | --- |
| `POST /auth/login` | Cuentas precargadas; devuelve un token de acceso de corta duración. |
| `POST /withdrawals` | Cliente; la API toma el propietario de la identidad autenticada. |
| `GET /withdrawals/{id}` | Cliente propietario u operador. |
| `GET /withdrawals?status=pending` | Operador; permite encontrar solicitudes para revisar. |
| `POST /withdrawals/{id}/decision` | Operador; aprueba o rechaza un retiro pendiente. |
| `GET /audit-events` | Auditor; historial de solo lectura, paginado y filtrable por actor y rango de fechas. |

La API devuelve `401` si no puede autenticar la solicitud, `403` si el rol no permite la operación y `404` para un retiro inexistente o ajeno cuando lo consulta un cliente. Una decisión sobre un retiro ya resuelto devuelve `409`; una entrada inválida, `422`.

Las contraseñas se guardan como hashes. La API valida el token y carga el rol vigente desde la base en cada solicitud autenticada. No hay endpoints para registrar usuarios ni modificar roles. La configuración sensible se obtiene del entorno y no se registra en logs.

## Datos y consistencia

- `users`: identificador, nombre de usuario único, hash de contraseña y rol permitido.
- `withdrawals`: identificador, propietario, importe positivo expresado en centavos de ARS, estado (`pending`, `approved` o `rejected`) y fecha de creación.
- `audit_events`: identificador, referencias al actor y al retiro, acción, estado anterior y nuevo, y fecha con zona horaria. No guarda credenciales ni cuerpos completos de solicitudes. La API no expone operaciones de edición o borrado del historial.

La creación y cada decisión escriben el retiro y su evento en una misma transacción. La decisión actualiza únicamente solicitudes pendientes: si dos operadores deciden en simultáneo, solo una decisión puede prosperar. Si no se guarda el evento, tampoco se confirma el cambio.

La consulta de auditoría ordena primero por fecha descendente y luego por ID descendente para que el orden sea estable entre eventos con la misma fecha. El rango de fechas incluye el inicio y excluye el fin. Se usará un índice compuesto para la consulta por actor y fecha, y se documentará el plan con `EXPLAIN ANALYZE` sobre datos ficticios.

## Verificación y entrega

Las pruebas de integración usan PostgreSQL y cubren el recorrido completo, la consulta de un retiro ajeno, la imposibilidad de que un auditor tome una decisión, el rechazo de una segunda decisión y la reversión del cambio si falla el registro del evento.

El primer hito es reproducir el flujo localmente y documentarlo en el README. El segundo es publicarlo bajo HTTPS con una base exclusiva de demo y datos ficticios. La integración con LLMs queda fuera de esta primera versión.
