import os

import psycopg
from psycopg.conninfo import conninfo_to_dict

from app.auth import password_hasher
from app.db import connect

ACCOUNTS = (("client_a", "client"), ("client_b", "client"),
            ("operator", "operator"), ("auditor", "auditor"))


def main() -> None:
    accounts = []
    for username, role in ACCOUNTS:
        variable = f"DEMO_{username.upper()}_PASSWORD"
        password = os.environ.get(variable)
        if not password:
            raise SystemExit(f"Set {variable} before running the demo seed.")
        accounts.append((username, role, password))

    error = "Set DATABASE_URL to audit_dev or a disposable audit_test_* database at 127.0.0.1:55432."
    try:
        params = conninfo_to_dict(os.environ.get("DATABASE_URL", ""))
    except psycopg.ProgrammingError:
        raise SystemExit(error) from None
    if (
        params.keys() != {"host", "port", "dbname", "user", "password"}
        or (params["host"], params["port"]) != ("127.0.0.1", "55432")
        or not (params["dbname"] == "audit_dev" or params["dbname"].startswith("audit_test_"))
        or "PGHOSTADDR" in os.environ or "PGSERVICE" in os.environ
    ):
        raise SystemExit(error)

    results = []
    with connect() as conn:
        for username, role, password in accounts:
            result = conn.execute(
                "INSERT INTO public.users (username, role, password_hash) VALUES (%s, %s, %s) "
                "ON CONFLICT (username) DO NOTHING RETURNING id",
                (username, role, password_hasher.hash(password)),
            ).fetchone()
            results.append((username, result is not None))
    for username, created in results:
        print(f"{username}: {'created' if created else 'skipped (already exists)'}")


if __name__ == "__main__":
    main()
