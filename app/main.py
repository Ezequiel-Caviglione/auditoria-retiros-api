import psycopg
from fastapi import FastAPI, Response
from fastapi.encoders import jsonable_encoder

from app.auth import bearer, router as auth_router
from app.db import connect

app = FastAPI()
app.include_router(auth_router)

_default_openapi = app.openapi


def _openapi_with_auth():
    schema = _default_openapi()
    # Show Authorize before the API has any protected routes of its own.
    schemes = schema.setdefault("components", {}).setdefault("securitySchemes", {})
    schemes.setdefault(bearer.scheme_name, jsonable_encoder(bearer.model, exclude_none=True))
    return schema


app.openapi = _openapi_with_auth


@app.get("/health")
def health(response: Response) -> dict[str, str]:
    try:
        with connect() as conn:
            conn.execute("SELECT 1")
    except (KeyError, psycopg.Error):
        response.status_code = 503
        return {"status": "unavailable"}
    return {"status": "ok"}
