CREATE TABLE IF NOT EXISTS {schema}.rule_sets (
    id text NOT NULL,
    version text NOT NULL,
    status text NOT NULL CHECK (status IN ('DRAFT', 'PUBLISHED')),
    sha256 text NOT NULL,
    scopes jsonb NOT NULL,
    "createdAt" timestamptz NOT NULL,
    "publishedAt" timestamptz,
    PRIMARY KEY (id, version),
    CHECK ((status = 'DRAFT' AND "publishedAt" IS NULL)
        OR (status = 'PUBLISHED' AND "publishedAt" IS NOT NULL))
);
