# Hosted stores on this computer (tests only)

PostgreSQL 17 and an S3-compatible server (SeaweedFS, Apache-2.0) in Docker, so the hosted
stores of M10d (records in PostgreSQL, drawings and workbooks in a bucket) can be tested without
any account anywhere. Everything here is synthetic: the passwords are for this stack only, both
ports answer only this computer (127.0.0.1), and the data lives in two Docker volumes.

MinIO is not used: its community edition is no longer distributed as images (2025-2026).

## Run the tests on it

    uv sync --extra hosted
    docker compose -f deploy/hosted-test/compose.yaml up -d --wait
    BUILDMETRIC_TEST_STORE=hosted uv run --extra hosted pytest
    docker compose -f deploy/hosted-test/compose.yaml down -v      # deletes the data too

`BUILDMETRIC_TEST_STORE=hosted` runs every app the tests create on its own new schema and key
prefix, and the object-store tests (`tests/test_objects.py`) on PostgreSQL with two roles and
with one, and on the S3 server. The settings come from `test.env`.

Without the variable, `uv run pytest` runs as before and skips what needs this stack. On
PowerShell: `$env:BUILDMETRIC_TEST_STORE = "hosted"; uv run --extra hosted pytest`.

## Two database roles, or one

`initdb/01-roles.sql` makes the two databases the tests use:

- `buildmetric`, owned by `buildmetric_owner`, who runs `buildmetric storage init` (the tables,
  the rules and the triggers); the app signs in as `buildmetric_app`, which may read and write
  rows only. It cannot change or delete a line of an audit log, a baseline, or the triggers.
- `buildmetric_single`, where one role does both, as on a managed PostgreSQL with a single
  account. The triggers still refuse to change an audit line or a baseline; only someone signed
  in as that role could drop them (`buildmetric storage check` says so).

## Run the app on it

    docker compose -f deploy/hosted-test/compose.yaml up -d --wait
    # PowerShell: set each variable with $env:NAME = "value"
    export BUILDMETRIC_STORE=hosted
    export BUILDMETRIC_DATABASE_ADMIN_URL='postgresql://buildmetric_owner:synthetic-owner-password@127.0.0.1:55432/buildmetric?sslmode=disable'
    export BUILDMETRIC_DATABASE_URL='postgresql://buildmetric_app:synthetic-app-password@127.0.0.1:55432/buildmetric?sslmode=disable'
    export BUILDMETRIC_S3_ENDPOINT=http://127.0.0.1:58333
    export BUILDMETRIC_S3_BUCKET=buildmetric
    export BUILDMETRIC_S3_ACCESS_KEY_ID=buildmetric-test-key
    export BUILDMETRIC_S3_SECRET_ACCESS_KEY=synthetic-s3-secret-for-tests-only
    export BUILDMETRIC_S3_REGION=us-east-1
    uv run --extra hosted buildmetric storage init --app-role buildmetric_app --create-bucket
    uv run --extra hosted buildmetric storage check
    uv run --extra hosted buildmetric serve

`sslmode=disable` is allowed here because the database is on this computer; anywhere else the
URL needs `sslmode=require`, and the certificate is always checked.

To copy a data folder in (a folder of synthetic projects only), and back out:

    uv run --extra hosted buildmetric storage migrate --data out/demo-data        # shows what, copies nothing
    uv run --extra hosted buildmetric storage migrate --data out/demo-data --yes
    uv run --extra hosted buildmetric storage export --to out/exported

Each copy reads every object back and compares its size and SHA-256, and writes its record (every
key, size and SHA-256) into the data folder's `migrations/`, or where `--manifest` says.
