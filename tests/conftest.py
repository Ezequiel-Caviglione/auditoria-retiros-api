import os
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from app.main import app

SCHEMA = Path(__file__).resolve().parents[1] / "sql" / "001_initial.sql"


@pytest.fixture
def db():
    error = (
        "Set TEST_DATABASE_URL to local Compose PostgreSQL at 127.0.0.1:55432/postgres "
        "with only user and password credentials, and unset PGHOSTADDR and PGSERVICE."
    )
    try:
        params = conninfo_to_dict(os.environ.get("TEST_DATABASE_URL", ""))
    except psycopg.ProgrammingError:
        pytest.fail(error, pytrace=False)
    if (
        params.keys() != {"host", "port", "dbname", "user", "password"}
        or params["host"] != "127.0.0.1"
        or params["port"] != "55432"
        or params["dbname"] != "postgres"
        or not params["user"]
        or not params["password"]
        or "PGHOSTADDR" in os.environ
        or "PGSERVICE" in os.environ
    ):
        pytest.fail(error, pytrace=False)

    name = f"audit_test_{uuid4().hex}"
    identifier = sql.Identifier(name)
    admin_dsn = make_conninfo(**params)
    test_dsn = make_conninfo(admin_dsn, dbname=name)
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(identifier))
        try:
            with psycopg.connect(test_dsn) as conn:
                conn.execute(SCHEMA.read_text(encoding="utf-8"))
            yield test_dsn
        finally:
            admin.execute(sql.SQL("DROP DATABASE {}").format(identifier))


@pytest.fixture
def client(db, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", db)
    with TestClient(app) as test_client:
        yield test_client
