# Calypsa Release Checklist

Use this checklist for every production release. CI success and production approval are separate gates.

## A. Source and CI gate

- [ ] Confirm the intended branch and commit are correct.
- [ ] Confirm no secrets, credentials, private URLs or local environment files are committed.
- [ ] Confirm Python 3.11, 3.12 and 3.13 unit-test jobs pass.
- [ ] Confirm dashboard tests and production build pass.
- [ ] Confirm PostgreSQL 16 migration upgrade, `alembic check` and backup/restore integration pass.
- [ ] Confirm API and frontend container builds pass.
- [ ] Review the migration graph and ensure there is one Alembic head.
- [ ] Complete the compatibility pass: prefix/slash parity, help/usage, RBAC, audit logging, tests, docs and lifecycle hooks.
- [ ] Review the diff and release notes; confirm no unrelated behavior was removed.

## B. Production database gate (only when applicable)

- [ ] Confirm a recent provider backup/snapshot completed and its recovery path is understood.
- [ ] Review migration lock/availability implications and schedule a maintenance window if needed.
- [ ] Confirm the observed production Alembic revision and expected target head.
- [ ] Assign one operator to run `alembic upgrade head` once; no parallel migration runners.
- [ ] Verify the resulting revision and relevant data paths before deploying dependent application code.
- [ ] Do not use downgrade as an unreviewed rollback.

## C. Railway deployment gate

- [ ] Confirm the existing Calypsa worker service is the intended target; do not create a duplicate worker.
- [ ] Confirm required variables exist in Railway without copying their values into logs or chat.
- [ ] Deploy the intended commit and wait for Railway `SUCCESS`.
- [ ] Verify the deployment commit hash.
- [ ] Inspect startup logs for Discord login and expected guild connection.
- [ ] Verify database connectivity, scheduler, audit outbox and critical command paths.
- [ ] Verify one representative prefix and slash command for each changed command family.
- [ ] If the dashboard is separately provisioned, verify API health, OAuth callback, session cookie flags, RBAC and frontend proxy; otherwise explicitly mark dashboard deployment as not provisioned.

## D. Rollback and closure

- [ ] Identify the last known-good application commit.
- [ ] Confirm whether a schema migration was applied and whether the old application is schema-compatible.
- [ ] Roll back application code only when schema compatibility is established.
- [ ] Preserve PostgreSQL data and audit evidence; no destructive restore without explicit review.
- [ ] Record commit, migration revision, Railway deployment ID, CI run and smoke-test outcome.
- [ ] Update the implementation roadmap with verified status only.

## Current project caveats

- The current Railway topology has the existing Discord worker and PostgreSQL. Dashboard API/frontend provisioning remains a separate, cost-bearing decision requiring OAuth credentials and a public frontend domain.
- Production database migration is a deliberate one-off operation. Neither the Discord worker nor dashboard API runs Alembic automatically.
- CI migration tests use an ephemeral PostgreSQL database and do not modify production data.
