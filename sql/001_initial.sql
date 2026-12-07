CREATE TABLE users (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    username text NOT NULL UNIQUE,
    password_hash text NOT NULL,
    role text NOT NULL CHECK (role IN ('client', 'operator', 'auditor'))
);

CREATE TABLE withdrawals (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    owner_id bigint NOT NULL REFERENCES users (id),
    amount_cents bigint NOT NULL CHECK (amount_cents > 0),
    status text NOT NULL CHECK (status IN ('pending', 'approved', 'rejected')),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE audit_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    actor_id bigint NOT NULL REFERENCES users (id),
    withdrawal_id bigint NOT NULL REFERENCES withdrawals (id),
    action text NOT NULL,
    previous_status text,
    new_status text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT audit_events_valid_transition CHECK (
        (action = 'created' AND previous_status IS NULL AND new_status = 'pending')
        OR (action IN ('approved', 'rejected')
            AND previous_status IS NOT DISTINCT FROM 'pending'
            AND new_status = action)
    )
);

CREATE INDEX audit_events_actor_date_idx ON audit_events (actor_id, created_at DESC, id DESC);
