CREATE TABLE jobs (
    id TEXT PRIMARY KEY,
    snapshot TEXT NOT NULL,
    input_png BYTEA NOT NULL,
    result_png BYTEA,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    updated_at TEXT NOT NULL,
    result_expires_at TEXT
);
CREATE TABLE job_history (
    seq BIGSERIAL PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id),
    status TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);
CREATE TABLE idempotency_keys (
    key TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL,
    job_id TEXT NOT NULL REFERENCES jobs(id),
    expires_at TEXT NOT NULL
);
