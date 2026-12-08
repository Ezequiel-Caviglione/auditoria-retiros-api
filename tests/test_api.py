import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from time import monotonic, sleep, time

import jwt
import psycopg
import pytest
from argon2 import PasswordHasher, Type
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.errors import CheckViolation, ForeignKeyViolation

from app.main import app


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


@pytest.fixture
def withdrawal_auth(client, users, jwt_secret):
    def login(username):
        response = client.post(
            "/auth/login", data={"username": username, "password": users[username][1]},
        )
        assert response.status_code == 200
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    return login


def create_withdrawal(client, headers, amount=10000):
    response = client.post("/withdrawals", json={"amount_cents": amount}, headers=headers)
    assert response.status_code == 201
    return response.json()


def withdrawal_events(db, withdrawal_id):
    with psycopg.connect(db) as conn:
        return conn.execute(
            "SELECT actor_id, action, previous_status, new_status FROM public.audit_events "
            "WHERE withdrawal_id = %s ORDER BY id", (withdrawal_id,),
        ).fetchall()


def test_withdrawal_routes_require_authentication(client):
    for response in (
        client.post("/withdrawals", json={"amount_cents": 10000}),
        client.get("/withdrawals/1"),
        client.get("/withdrawals?status=pending"),
        client.post("/withdrawals/1/decision", json={"decision": "approved"}),
    ):
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"


def test_withdrawal_routes_advertise_oauth_in_openapi(client):
    schema = client.get("/openapi.json").json()
    schemes = schema["components"]["securitySchemes"]
    for path, method in (
        ("/withdrawals", "post"), ("/withdrawals", "get"),
        ("/withdrawals/{id}", "get"), ("/withdrawals/{id}/decision", "post"),
    ):
        security, = schema["paths"][path][method]["security"]
        scheme, = security
        assert schemes[scheme]["flows"]["password"]["tokenUrl"] == "auth/login"


def test_withdrawal_creation_and_detail_enforce_ownership(client, db, users, withdrawal_auth):
    owner = withdrawal_auth("client_a")
    other = withdrawal_auth("client_b")
    withdrawal = create_withdrawal(client, owner, amount=2**63 - 1)
    withdrawal_id = withdrawal["id"]
    assert isinstance(withdrawal_id, int) and withdrawal_id > 0
    assert datetime.fromisoformat(withdrawal["created_at"]).utcoffset() is not None
    assert withdrawal == {
        "id": withdrawal_id, "owner_id": users["client_a"][0], "amount_cents": 2**63 - 1,
        "status": "pending", "created_at": withdrawal["created_at"],
    }
    path = f"/withdrawals/{withdrawal_id}"
    for headers in (owner, withdrawal_auth("operator")):
        detail = client.get(path, headers=headers)
        assert detail.status_code == 200
        assert detail.json() == withdrawal
    hidden = client.get(path, headers=other)
    missing = client.get("/withdrawals/9223372036854775807", headers=other)
    assert hidden.status_code == missing.status_code == 404
    assert hidden.json() == missing.json()
    assert withdrawal_events(db, withdrawal_id) == [(users["client_a"][0], "created", None, "pending")]


def test_withdrawal_routes_enforce_roles(client, db, withdrawal_auth):
    owner = withdrawal_auth("client_a")
    operator = withdrawal_auth("operator")
    auditor = withdrawal_auth("auditor")
    withdrawal_id = create_withdrawal(client, owner)["id"]
    path = f"/withdrawals/{withdrawal_id}"
    for headers in (operator, auditor):
        assert client.post("/withdrawals", json={"amount_cents": 1}, headers=headers).status_code == 403
    assert client.get(path, headers=auditor).status_code == 403
    for headers in (owner, auditor):
        assert client.get("/withdrawals?status=pending", headers=headers).status_code == 403
        assert client.post(f"{path}/decision", json={"decision": "approved"}, headers=headers).status_code == 403
    assert client.get(path, headers=owner).json()["status"] == "pending"
    with psycopg.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM public.withdrawals").fetchone() == (1,)
        assert conn.execute("SELECT count(*) FROM public.audit_events").fetchone() == (1,)


def test_withdrawal_validation_rejects_invalid_inputs_without_writes(client, db, withdrawal_auth):
    owner = withdrawal_auth("client_a")
    operator = withdrawal_auth("operator")
    for amount in (0, -1, 2**63, True, "100", 100.0, None):
        response = client.post("/withdrawals", json={"amount_cents": amount}, headers=owner)
        assert response.status_code == 422, amount
    for payload in ({}, {"amount_cents": 100, "owner_id": 2}):
        assert client.post("/withdrawals", json=payload, headers=owner).status_code == 422
    withdrawal_id = create_withdrawal(client, owner)["id"]
    for invalid_id in (0, -1, 2**63, "not-an-id"):
        path = f"/withdrawals/{invalid_id}"
        assert client.get(path, headers=owner).status_code == 422
        assert client.post(f"{path}/decision", json={"decision": "approved"}, headers=operator).status_code == 422
    for payload in ({}, {"decision": "pending"}, {"decision": "approved", "actor_id": 2}):
        response = client.post(f"/withdrawals/{withdrawal_id}/decision", json=payload, headers=operator)
        assert response.status_code == 422
    assert client.get("/withdrawals?status=unknown", headers=operator).status_code == 422
    with psycopg.connect(db) as conn:
        assert conn.execute("SELECT status FROM public.withdrawals").fetchall() == [("pending",)]
        assert conn.execute("SELECT action FROM public.audit_events").fetchall() == [("created",)]


@pytest.mark.parametrize("decision", ["approved", "rejected"])
def test_withdrawal_operator_resolves_pending_once(client, db, users, withdrawal_auth, decision):
    operator = withdrawal_auth("operator")
    withdrawal = create_withdrawal(client, withdrawal_auth("client_a"))
    pending = "/withdrawals?status=pending"
    listing = client.get(pending, headers=operator)
    assert listing.status_code == 200
    assert listing.json() == [withdrawal]

    withdrawal_id = withdrawal["id"]
    path = f"/withdrawals/{withdrawal_id}/decision"
    response = client.post(path, json={"decision": decision}, headers=operator)
    assert response.status_code == 200
    assert response.json() == {**withdrawal, "status": decision}
    assert client.get(pending, headers=operator).json() == []
    assert client.post(path, json={"decision": decision}, headers=operator).status_code == 409
    missing = client.post(
        "/withdrawals/9223372036854775807/decision", json={"decision": decision}, headers=operator,
    )
    assert missing.status_code == 404
    assert withdrawal_events(db, withdrawal_id) == [
        (users["client_a"][0], "created", None, "pending"),
        (users["operator"][0], decision, "pending", decision),
    ]


@pytest.mark.parametrize("action", ["created", "approved"])
def test_withdrawal_rolls_back_when_audit_insert_fails(client, db, users, withdrawal_auth, action):
    owner = withdrawal_auth("client_a")
    if action == "created":
        path, payload, headers = "/withdrawals", {"amount_cents": 10000}, owner
    else:
        withdrawal_id = create_withdrawal(client, owner)["id"]
        path = f"/withdrawals/{withdrawal_id}/decision"
        payload, headers = {"decision": "approved"}, withdrawal_auth("operator")

    with psycopg.connect(db) as conn:
        conn.execute("""
            CREATE FUNCTION public.fail_audit_insert() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF NEW.action IN ('created', 'approved') THEN
                    RAISE EXCEPTION 'audit insert failed';
                END IF;
                RETURN NEW;
            END;
            $$
        """)
        conn.execute("""
            CREATE TRIGGER fail_audit_insert BEFORE INSERT ON public.audit_events
            FOR EACH ROW EXECUTE FUNCTION public.fail_audit_insert()
        """)
    try:
        with TestClient(app, raise_server_exceptions=False) as failing_client:
            assert failing_client.post(path, json=payload, headers=headers).status_code == 500
        if action == "created":
            with psycopg.connect(db) as conn:
                assert conn.execute("SELECT count(*) FROM public.withdrawals").fetchone() == (0,)
                assert conn.execute("SELECT count(*) FROM public.audit_events").fetchone() == (0,)
        else:
            detail = client.get(f"/withdrawals/{withdrawal_id}", headers=owner)
            assert detail.status_code == 200
            assert detail.json()["status"] == "pending"
            assert withdrawal_events(db, withdrawal_id) == [
                (users["client_a"][0], "created", None, "pending"),
            ]
    finally:
        with psycopg.connect(db) as conn:
            conn.execute("DROP TRIGGER fail_audit_insert ON public.audit_events")
            conn.execute("DROP FUNCTION public.fail_audit_insert()")

    assert client.post(path, json=payload, headers=headers).status_code == (201 if action == "created" else 200)


def test_concurrent_withdrawal_decisions_commit_only_one_event(client, db, users, withdrawal_auth):
    operator = withdrawal_auth("operator")
    withdrawal_id = create_withdrawal(client, withdrawal_auth("client_a"))["id"]
    path = f"/withdrawals/{withdrawal_id}/decision"

    with ThreadPoolExecutor(max_workers=2) as pool, psycopg.connect(db, autocommit=True) as observer:
        with psycopg.connect(db) as lock:
            lock.execute("SELECT id FROM public.withdrawals WHERE id = %s FOR UPDATE", (withdrawal_id,))
            attempts = [
                pool.submit(client.post, path, json={"decision": decision}, headers=operator)
                for decision in ("approved", "rejected")
            ]
            # Release the row only after both HTTP requests are waiting on PostgreSQL locks.
            deadline = monotonic() + 5
            while observer.execute(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE datname = current_database() AND wait_event_type = 'Lock'"
            ).fetchone()[0] < 2:
                assert monotonic() < deadline, "Both decisions did not reach the locked row"
                sleep(0.01)

        responses = [attempt.result(timeout=5) for attempt in attempts]

    assert sorted(response.status_code for response in responses) == [200, 409]
    winner = "approved" if responses[0].status_code == 200 else "rejected"
    assert client.get(f"/withdrawals/{withdrawal_id}", headers=operator).json()["status"] == winner
    assert withdrawal_events(db, withdrawal_id) == [
        (users["client_a"][0], "created", None, "pending"),
        (users["operator"][0], winner, "pending", winner),
    ]


def test_audit_list_requires_authentication(client):
    response = client.get("/audit-events")
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.parametrize("username", ["client_a", "operator"])
def test_audit_list_is_auditor_only(client, withdrawal_auth, username):
    assert client.get("/audit-events", headers=withdrawal_auth(username)).status_code == 403


def test_audit_http_flow_finds_approval_with_actor_and_date_filters(client, db, users, withdrawal_auth):
    owner = withdrawal_auth("client_a")
    other = withdrawal_auth("client_b")
    operator = withdrawal_auth("operator")
    auditor = withdrawal_auth("auditor")
    withdrawal = create_withdrawal(client, owner)
    path = f"/withdrawals/{withdrawal['id']}"
    assert client.get(path, headers=owner).status_code == 200
    assert client.get(path, headers=other).status_code == 404
    assert client.get("/withdrawals?status=pending", headers=operator).json() == [withdrawal]
    decision = client.post(f"{path}/decision", json={"decision": "approved"}, headers=operator)
    assert decision.status_code == 200
    assert decision.json()["status"] == "approved"

    with psycopg.connect(db) as conn:
        event_id, timestamp = conn.execute(
            "SELECT id, created_at FROM public.audit_events WHERE action = 'approved'"
        ).fetchone()

    actor_id = users["operator"][0]
    start = timestamp.astimezone(timezone(timedelta(hours=-3))).isoformat()
    response = client.get("/audit-events", headers=auditor, params={
        "actor_id": actor_id, "start": start, "limit": 1, "offset": 0,
    })
    assert response.status_code == 200
    event, = response.json()
    assert event == {
        "id": event_id, "actor_id": actor_id, "withdrawal_id": withdrawal["id"],
        "action": "approved", "previous_status": "pending", "new_status": "approved",
        "created_at": event["created_at"],
    }
    assert datetime.fromisoformat(event["created_at"]) == timestamp

    for params, expected in (
        ({"actor_id": actor_id}, ["approved"]),
        ({"actor_id": actor_id, "end": start}, []),
        ({"start": start, "end": (timestamp + timedelta(seconds=1)).isoformat()}, ["approved"]),
        ({"actor_id": actor_id, "offset": 1}, []),
        ({}, ["approved", "created"]),
    ):
        response = client.get("/audit-events", headers=auditor, params=params)
        assert response.status_code == 200
        assert [event["action"] for event in response.json()] == expected


def test_audit_pages_break_timestamp_ties_by_descending_id(client, db, withdrawal_auth):
    owner = withdrawal_auth("client_a")
    auditor = withdrawal_auth("auditor")
    first = create_withdrawal(client, owner)
    second = create_withdrawal(client, owner)
    older = create_withdrawal(client, owner)
    with psycopg.connect(db) as conn:
        conn.execute(
            "UPDATE public.audit_events SET created_at = CASE WHEN withdrawal_id = %s "
            "THEN %s ELSE %s END",
            (older["id"], datetime(2025, 12, 31, tzinfo=timezone.utc),
             datetime(2026, 1, 1, tzinfo=timezone.utc)),
        )

    events = []
    for offset in (0, 1, 2):
        response = client.get("/audit-events", headers=auditor, params={
            "limit": 1, "offset": offset,
        })
        assert response.status_code == 200
        event, = response.json()
        events.append(event)
    assert events[0]["created_at"] == events[1]["created_at"]
    assert events[0]["id"] > events[1]["id"]
    assert [event["withdrawal_id"] for event in events] == [second["id"], first["id"], older["id"]]


def test_audit_list_rejects_invalid_dates_actor_and_paging(client, withdrawal_auth):
    auditor = withdrawal_auth("auditor")
    start = "2026-01-01T00:00:00Z"
    for params in (
        {"start": "2026-01-01T00:00:00"}, {"end": "2026-01-02T00:00:00"},
        {"start": "not-a-date"}, {"start": "1767225600"},
        {"start": start, "end": "2025-01-01T00:00:00Z"},
        {"start": start, "end": "2025-12-31T21:00:00-03:00"},
        {"actor_id": "abc"}, {"actor_id": 0}, {"actor_id": 2**63},
        {"limit": 0}, {"limit": 101}, {"limit": "1.5"},
        {"offset": -1}, {"offset": 2**63}, {"offset": "0.5"},
    ):
        assert client.get("/audit-events", headers=auditor, params=params).status_code == 422, params
    response = client.get("/audit-events", headers=auditor, params={"limit": 100, "offset": 0})
    assert response.status_code == 200
    assert response.json() == []
