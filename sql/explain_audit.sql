\pset pager off
\set ON_ERROR_STOP on

BEGIN;
SHOW server_version;

-- Copy the column layout without the production indexes or foreign keys.
CREATE TEMP TABLE audit_events (
    LIKE public.audit_events INCLUDING CONSTRAINTS INCLUDING IDENTITY,
    PRIMARY KEY (id)
) ON COMMIT DROP;

-- 20,000 events, 200 per actor, spanning both sides of the date bound.
INSERT INTO pg_temp.audit_events
    (actor_id, withdrawal_id, action, previous_status, new_status, created_at)
SELECT 1 + ((n - 1) % 100), n, 'approved', 'pending', 'approved',
       TIMESTAMPTZ '2025-12-31T23:00:00Z' + (n - 1) * INTERVAL '1 second'
FROM generate_series(1, 20000) AS g(n);

ANALYZE pg_temp.audit_events;

\echo Before the composite index
EXPLAIN (ANALYZE, BUFFERS)
SELECT id, created_at FROM pg_temp.audit_events
WHERE actor_id = 42 AND created_at >= TIMESTAMPTZ '2026-01-01T00:00:00Z'
ORDER BY created_at DESC, id DESC LIMIT 50;

CREATE INDEX audit_events_actor_date_idx
    ON pg_temp.audit_events (actor_id, created_at DESC, id DESC);
ANALYZE pg_temp.audit_events;

\echo After the composite index
EXPLAIN (ANALYZE, BUFFERS)
SELECT id, created_at FROM pg_temp.audit_events
WHERE actor_id = 42 AND created_at >= TIMESTAMPTZ '2026-01-01T00:00:00Z'
ORDER BY created_at DESC, id DESC LIMIT 50;

ROLLBACK;
