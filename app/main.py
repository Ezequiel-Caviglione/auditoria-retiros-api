import psycopg
from fastapi import FastAPI, Response

from app.audit import router as audit_router
from app.auth import router as auth_router
from app.db import connect
from app.withdrawals import router as withdrawals_router

TAGS = [
    {"name": "Autenticación", "description": "Inicio de sesión y emisión del token de acceso."},
    {"name": "Retiros", "description": "Solicitudes de retiro, consulta y decisión del operador."},
    {"name": "Auditoría", "description": "Consulta del historial de eventos de auditoría."},
    {"name": "Estado", "description": "Disponibilidad del servicio y su base de datos."},
]

app = FastAPI(
    title="Auditoría de retiros",
    description=(
        "API local de retiros simulados. Permite iniciar sesión, solicitar un retiro, "
        "aprobarlo o rechazarlo y consultar el historial, sin mover dinero. Cada escritura "
        "guarda su evento de auditoría en la misma transacción."
    ),
    version="0.1.0",
    openapi_tags=TAGS,
)
app.include_router(auth_router, tags=["Autenticación"])
app.include_router(withdrawals_router, tags=["Retiros"])
app.include_router(audit_router, tags=["Auditoría"])


@app.get("/health", tags=["Estado"])
def health(response: Response) -> dict[str, str]:
    try:
        with connect() as conn:
            conn.execute("SELECT 1")
    except (KeyError, psycopg.Error):
        response.status_code = 503
        return {"status": "unavailable"}
    return {"status": "ok"}
