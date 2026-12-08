import psycopg
from fastapi import FastAPI, Response

from app.audit import router as audit_router
from app.auth import router as auth_router
from app.db import connect
from app.withdrawals import router as withdrawals_router

app = FastAPI()
app.include_router(auth_router)
app.include_router(withdrawals_router)
app.include_router(audit_router)


@app.get("/health")
def health(response: Response) -> dict[str, str]:
    try:
        with connect() as conn:
            conn.execute("SELECT 1")
    except (KeyError, psycopg.Error):
        response.status_code = 503
        return {"status": "unavailable"}
    return {"status": "ok"}
