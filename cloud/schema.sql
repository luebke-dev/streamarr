BEGIN;
SELECT pg_advisory_xact_lock(781217);
CREATE TABLE IF NOT EXISTS pilot (
    id int PRIMARY KEY CHECK(id=1),
    capacity int NOT NULL CHECK(capacity=100),
    issued int NOT NULL CHECK(issued BETWEEN 0 AND capacity),
    phase text NOT NULL CHECK(phase IN ('open','full'))
);
INSERT INTO pilot VALUES(1,100,0,'open') ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS grants (
    household uuid PRIMARY KEY CHECK(household <> '00000000-0000-0000-0000-000000000000'),
    slot int UNIQUE NOT NULL CHECK(slot BETWEEN 1 AND 100)
);
CREATE TABLE IF NOT EXISTS accounts (
    household uuid PRIMARY KEY,
    issuer text NOT NULL,
    subject text NOT NULL,
    public_key text UNIQUE,
    UNIQUE(issuer,subject)
);
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS linked_email text;
CREATE TABLE IF NOT EXISTS linking (
    state text PRIMARY KEY,
    public_key text NOT NULL,
    verifier text,
    nonce text NOT NULL,
    expires timestamptz NOT NULL DEFAULT now()+interval '10 minutes',
    subject text,
    issuer text,
    email text,
    approval text UNIQUE,
    approved boolean NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS linking_expires ON linking(expires);
CREATE UNIQUE INDEX IF NOT EXISTS linking_approved ON linking(public_key) WHERE approved;
CREATE TABLE IF NOT EXISTS relay_sources (
    source text PRIMARY KEY,
    cursor_bytes bigint NOT NULL DEFAULT 0,
    checked_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS relay_usage (
    household uuid NOT NULL REFERENCES accounts(household),
    month date NOT NULL,
    sent_bytes bigint NOT NULL CHECK(sent_bytes>=0),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (household,month)
);
CREATE TABLE IF NOT EXISTS relay_requests (
    household uuid NOT NULL REFERENCES accounts(household),
    nonce text NOT NULL,
    expires timestamptz NOT NULL DEFAULT now()+interval '3 minutes',
    PRIMARY KEY (household,nonce)
);
CREATE INDEX IF NOT EXISTS relay_requests_expires ON relay_requests(expires);
CREATE TABLE IF NOT EXISTS link_dumps (
    household uuid NOT NULL REFERENCES accounts(household) ON DELETE CASCADE,
    id uuid NOT NULL,
    created timestamptz NOT NULL DEFAULT clock_timestamp(),
    parts integer NOT NULL CHECK(parts BETWEEN 1 AND 4096),
    received integer NOT NULL DEFAULT 0 CHECK(received BETWEEN 0 AND parts),
    bytes bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (household,id)
);
CREATE UNIQUE INDEX IF NOT EXISTS link_in_progress ON link_dumps(household) WHERE received < parts;
CREATE TABLE IF NOT EXISTS link_parts (
    household uuid NOT NULL,
    id uuid NOT NULL,
    part integer NOT NULL,
    payload bytea NOT NULL CHECK(octet_length(payload) BETWEEN 29 AND 524316),
    PRIMARY KEY (household,id,part),
    FOREIGN KEY (household,id) REFERENCES link_dumps(household,id) ON DELETE CASCADE
);
COMMIT;
