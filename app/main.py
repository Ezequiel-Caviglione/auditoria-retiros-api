import psycopg
from fastapi import FastAPI, Response

from app.db import connect

app = FastAPI()


@app.get("/health")
def health(response: Response) -> dict[str, str]:
    try:
        with connect() as conn:
            conn.execute("SELECT 1")
    except (KeyError, psycopg.Error):
        response.status_code = 503
        return {"status": "unavailable"}
    return {"status": "ok"}
