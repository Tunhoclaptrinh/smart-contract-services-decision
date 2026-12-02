CREATE SCHEMA IF NOT EXISTS {schema};
CREATE TABLE IF NOT EXISTS {schema}.evaluations (
    id uuid PRIMARY KEY,
    "milestoneId" text NOT NULL,
    "contractId" text NOT NULL,
    "organizationId" text NOT NULL,
    "ruleSetId" text NOT NULL,
    "ruleSetVersion" text NOT NULL,
    "ruleSetSha256" text NOT NULL,
    "factsSha256" text NOT NULL,
    "decisionSha256" text NOT NULL,
    decision text NOT NULL CHECK (decision IN ('RELEASE', 'HOLD', 'PENALTY', 'REJECT')),
    "payableVnd" text NOT NULL CHECK ("payableVnd" ~ '^[0-9]+$'),
    "penaltyVnd" text NOT NULL CHECK ("penaltyVnd" ~ '^[0-9]+$'),
    "plannedVnd" text NOT NULL CHECK ("plannedVnd" ~ '^[0-9]+$'),
    "legalWarning" boolean NOT NULL,
    confidence jsonb NOT NULL,
    "factsJson" jsonb NOT NULL,
    "resultJson" jsonb NOT NULL,
    "createdAt" timestamptz NOT NULL,
    actor jsonb NOT NULL,
    UNIQUE ("ruleSetId", "ruleSetVersion", "factsSha256"),
    CHECK ("payableVnd"::numeric <= "plannedVnd"::numeric)
);
CREATE INDEX IF NOT EXISTS evaluations_milestone_created_idx
    ON {schema}.evaluations ("milestoneId", "createdAt" DESC);
CREATE TABLE IF NOT EXISTS {schema}.traces (
    "evaluationId" uuid PRIMARY KEY REFERENCES {schema}.evaluations(id),
    trace jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS {schema}.outbox (
    id uuid PRIMARY KEY,
    event jsonb NOT NULL,
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    "sentAt" timestamptz
);
