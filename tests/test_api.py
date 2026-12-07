import psycopg
import pytest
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
