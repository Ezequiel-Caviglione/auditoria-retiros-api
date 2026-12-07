import subprocess
import sys
from time import time

import jwt
import psycopg
import pytest
from argon2 import PasswordHasher, Type
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.errors import CheckViolation, ForeignKeyViolation


@pytest.mark.parametrize(
    ("overrides", "pg_env"),
    [
        ({"host": "localhost"}, None),
        ({"port": "5432"}, None),
        ({"dbname": "audit_dev"}, None),
        ({"hostaddr": "192.0.2.1"}, None),
        ({"service": "other"}, None),
        ({"options": "-c search_path=other"}, None),
        ({}, "PGHOSTADDR"),
        ({}, "PGSERVICE"),
    ],
)
def test_db_fixture_rejects_non_compose_connection_before_connecting(
    overrides, pg_env, monkeypatch, request
):
    local_url = "postgresql://audit_local:audit_local@127.0.0.1:55432/postgres"
    monkeypatch.setenv("TEST_DATABASE_URL", make_conninfo(local_url, **overrides))
    monkeypatch.delenv("PGHOSTADDR", raising=False)
    monkeypatch.delenv("PGSERVICE", raising=False)
    if pg_env:
        monkeypatch.setenv(pg_env, "192.0.2.1" if pg_env == "PGHOSTADDR" else "other")

    def unexpected_connect(*args, **kwargs):
        pytest.fail("psycopg.connect was called before validating the test connection")

    monkeypatch.setattr(psycopg, "connect", unexpected_connect)
    with pytest.raises(pytest.fail.Exception, match="local Compose PostgreSQL"):
        request.getfixturevalue("db")


def test_database_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_login_issues_hs256_token_for_15_minutes(client, users, jwt_secret):
    user_id, password = users["client_a"]
    before = int(time())
    response = client.post("/auth/login", data={"username": "client_a", "password": password})
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    claims = jwt.decode(body["access_token"], jwt_secret, algorithms=["HS256"])
    assert claims["sub"] == str(user_id)
    assert before + 900 <= claims["exp"] <= int(time()) + 900


def test_login_rejects_unknown_user_and_wrong_password_alike(client, users, jwt_secret):
    unknown = client.post(
        "/auth/login", data={"username": "unknown", "password": users["client_a"][1]},
    )
    wrong = client.post("/auth/login", data={"username": "client_a", "password": "wrong"})
    for response in (unknown, wrong):
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"
    assert unknown.json() == wrong.json()


def test_login_rejects_blank_required_fields(client):
    response = client.post("/auth/login", data={"username": "client_a", "password": ""})
    assert response.status_code == 422


@pytest.mark.parametrize("secret", [None, "a" * 31, "é" * 15])
def test_login_rejects_missing_or_short_jwt_secret(client, users, monkeypatch, secret):
    monkeypatch.delenv("JWT_SECRET", raising=False)
    if secret is not None:
        monkeypatch.setenv("JWT_SECRET", secret)
    with pytest.raises(RuntimeError, match="JWT_SECRET.*32 bytes"):
        client.post(
            "/auth/login", data={"username": "client_a", "password": users["client_a"][1]},
        )


def test_login_is_available_in_swagger(client):
    assert client.get("/docs").status_code == 200
    schema = client.get("/openapi.json").json()
    login = schema["paths"]["/auth/login"]["post"]
    assert "application/x-www-form-urlencoded" in login["requestBody"]["content"]
    assert any(
        scheme.get("flows", {}).get("password", {}).get("tokenUrl") == "auth/login"
        for scheme in schema["components"]["securitySchemes"].values()
    )


def test_login_rejects_non_argon2id_hash(client, db, jwt_secret):
    with psycopg.connect(db) as conn:
        conn.execute(
            "INSERT INTO users (username, password_hash, role) VALUES (%s, %s, 'client')",
            ("legacy", PasswordHasher(type=Type.I).hash("legacy-password")),
        )
    response = client.post(
        "/auth/login", data={"username": "legacy", "password": "legacy-password"},
    )
    assert response.status_code == 401


@pytest.fixture
def protected_client(client):
    from app.auth import Actor, require_role

    test_app = FastAPI()

    @test_app.get("/operator")
    def operator_only(actor: Actor = Depends(require_role("operator"))):
        return actor

    with TestClient(test_app) as protected:
        yield protected


def test_role_dependency_reads_current_database_role(client, protected_client, db, users, jwt_secret):
    user_id, password = users["operator"]
    login = client.post("/auth/login", data={"username": "operator", "password": password})
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    allowed = protected_client.get("/operator", headers=headers)
    assert allowed.status_code == 200
    assert allowed.json() == {"id": user_id, "role": "operator"}

    with psycopg.connect(db) as conn:
        conn.execute("UPDATE users SET role = 'auditor' WHERE id = %s", (user_id,))
    assert protected_client.get("/operator", headers=headers).status_code == 403

    with psycopg.connect(db) as conn:
        conn.execute("DELETE FROM users WHERE id = %s", (user_id,))
    assert protected_client.get("/operator", headers=headers).status_code == 401


@pytest.mark.parametrize(
    "case", ["absent", "malformed", "expired", "missing_sub", "missing_exp", "wrong_algorithm",
             "wrong_signature", "invalid_sub", "invalid_exp"],
)
def test_role_dependency_rejects_invalid_token(protected_client, users, jwt_secret, case):
    claims = {"sub": str(users["operator"][0]), "exp": int(time()) + 900}
    if case == "expired":
        claims["exp"] = int(time()) - 1
    if case.startswith("missing_"):
        del claims[case.removeprefix("missing_")]
    if case == "invalid_sub":
        claims["sub"] = "99999999999999999999"
    if case == "invalid_exp":
        claims["exp"] = []
    token = jwt.encode(
        claims, jwt_secret + "different" if case == "wrong_signature" else jwt_secret,
        algorithm="HS384" if case == "wrong_algorithm" else "HS256",
    )
    headers = {} if case == "absent" else {
        "Authorization": "Bearer not-a-jwt" if case == "malformed" else f"Bearer {token}",
    }
    response = protected_client.get("/operator", headers=headers)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_seed_demo_requires_all_passwords_and_preserves_existing_users(db, monkeypatch):
    passwords = {
        "client_a": "test-only-client-a",
        "client_b": "test-only-client-b",
        "operator": "test-only-operator",
        "auditor": "test-only-auditor",
    }
    monkeypatch.setenv("DATABASE_URL", db)
    monkeypatch.delenv("DEMO_AUDITOR_PASSWORD", raising=False)
    for username, password in passwords.items():
        if username != "auditor":
            monkeypatch.setenv(f"DEMO_{username.upper()}_PASSWORD", password)

    command = [sys.executable, "-m", "scripts.seed_demo"]
    missing = subprocess.run(command, capture_output=True, text=True)
    assert missing.returncode != 0
    assert "DEMO_AUDITOR_PASSWORD" in missing.stderr
    with psycopg.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM users").fetchone() == (0,)

    monkeypatch.setenv("DEMO_AUDITOR_PASSWORD", passwords["auditor"])
    subprocess.run(command, check=True, capture_output=True, text=True)
    query = "SELECT username, role, password_hash FROM users ORDER BY username"
    with psycopg.connect(db) as conn:
        original = conn.execute(query).fetchall()
    assert [(username, role) for username, role, _ in original] == [
        ("auditor", "auditor"), ("client_a", "client"), ("client_b", "client"),
        ("operator", "operator"),
    ]
    for username, _, password_hash in original:
        assert password_hash.startswith("$argon2id$")
        assert PasswordHasher().verify(password_hash, passwords[username])

    monkeypatch.setenv("DEMO_CLIENT_A_PASSWORD", "test-only-different")
    repeated = subprocess.run(command, check=True, capture_output=True, text=True)
    assert "client_a: skipped" in repeated.stdout
    with psycopg.connect(db) as conn:
        assert conn.execute(query).fetchall() == original


def test_database_health_reports_unavailable_database(client, db, monkeypatch):
    missing_name = conninfo_to_dict(db)["dbname"] + "_missing"
    monkeypatch.setenv("DATABASE_URL", make_conninfo(db, dbname=missing_name))
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}


def test_schema_enforces_withdrawal_and_audit_constraints(db):
    with psycopg.connect(db) as conn:
        user_id = conn.execute(
            "INSERT INTO users (username, password_hash, role) "
            "VALUES ('demo', 'test-hash', 'client') RETURNING id"
        ).fetchone()[0]

        insert_withdrawal = (
            "INSERT INTO withdrawals (owner_id, amount_cents, status) "
            "VALUES (%s, %s, 'pending') RETURNING id"
        )
        with pytest.raises(CheckViolation), conn.transaction():
            conn.execute(insert_withdrawal, (user_id, 0))
        with pytest.raises(ForeignKeyViolation), conn.transaction():
            conn.execute(insert_withdrawal, (user_id + 1, 100))
        withdrawal_id = conn.execute(insert_withdrawal, (user_id, 100)).fetchone()[0]

        insert_event = (
            "INSERT INTO audit_events "
            "(actor_id, withdrawal_id, action, previous_status, new_status) "
            "VALUES (%s, %s, %s, %s, %s)"
        )
        for action, previous, new in [
            ("approved", None, "approved"),
            ("rejected", None, "rejected"),
            ("approved", "pending", "rejected"),
            ("created", "pending", "pending"),
        ]:
            with pytest.raises(CheckViolation), conn.transaction():
                conn.execute(insert_event, (user_id, withdrawal_id, action, previous, new))

        conn.execute(insert_event, (user_id, withdrawal_id, "created", None, "pending"))
        conn.execute(insert_event, (user_id, withdrawal_id, "approved", "pending", "approved"))

        rejected_id = conn.execute(insert_withdrawal, (user_id, 100)).fetchone()[0]
        conn.execute(insert_event, (user_id, rejected_id, "created", None, "pending"))
        conn.execute(insert_event, (user_id, rejected_id, "rejected", "pending", "rejected"))
