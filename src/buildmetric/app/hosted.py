"""The hosted stores (M10d): the records in PostgreSQL, drawings and workbooks in an S3-compatible
bucket (Cloudflare R2, or any server that speaks S3). Both implement ``objects.ObjectStore`` and
pass its tests (``tests/test_objects.py``); ``Store(docs=PostgresObjects(...),
blobs=S3Objects(...))`` is the app on them. Running BuildMetric on your own computer never needs
this module: its two libraries come with the optional extra (``uv sync --extra hosted``) and are
imported only here, when a hosted store is opened.

PostgreSQL (schema version 1, ``init_schema``):

    bm_objects (key, data, modified)    every object written whole (put, create, move, delete)
    bm_lines   (key, seq, data, at)     the audit logs, one row per append; never changed
    bm_schema  (version)

The rules of ``objects.py`` hold in the database too: a key check, audit logs only in
``bm_lines`` (a check constraint), triggers that refuse to change or delete a line of an audit log
or a baseline and to truncate either table. With two roles, the owner of the tables runs
``init_schema`` and the app signs in as a role given only SELECT and INSERT on ``bm_lines`` (and
SELECT, INSERT, UPDATE, DELETE on ``bm_objects``): it can neither drop the triggers nor change a
line. With one role (a managed database with a single account) the triggers still refuse; only a
person who signs in as that role could drop them.

Connections: a few pg8000 connections, kept and reused; one idle for longer than
``IDLE_CHECK_S`` is checked first (a free database suspends after a few idle minutes), and a broken
one is replaced, never retried after a statement was sent. TLS with the server's certificate
checked unless the URL says ``sslmode=disable``: pg8000's own default would try TLS unchecked and
fall back to an unencrypted connection, so it is never left to choose.

S3: path-style requests; checksums only where an operation needs one (boto3 since 1.36 adds them
to every request, which some S3-compatible servers refuse); ``create`` is a conditional write
(``If-None-Match: *``), ``append`` a conditional rewrite (``If-Match``) retried on a conflict;
``move`` copies, then deletes (a crash leaves both copies, never neither).
"""

from __future__ import annotations

import os
import re
import secrets
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from buildmetric.app.objects import (
    APPEND_ONLY,
    ObjectInfo,
    check_key,
    check_prefix_delete,
    check_write,
    temporary_copy,
)

SCHEMA_VERSION = 1
#: ``CREATE OR REPLACE TRIGGER`` needs PostgreSQL 14.
MIN_SERVER_VERSION = 140000
#: A pooled connection idle for longer than this is checked before it is used again.
IDLE_CHECK_S = 30.0
#: The longest one statement may run on the server, and the longest a socket waits.
STATEMENT_TIMEOUT_MS = 30_000
SOCKET_TIMEOUT_S = 60.0
POOL_SIZE = 5
#: How long a request waits for a free connection.
POOL_WAIT_S = 30.0

_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")
#: The key rule of ``objects.check_key`` and the audit-log and baseline rules, for the database.
_SQL_KEY = r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,120}(/[A-Za-z0-9_][A-Za-z0-9._-]{0,120})*$"
_SQL_APPEND_ONLY = r"^((projects|estimates)/[^/]+/|auth/)audit\.jsonl$"
_SQL_CREATE_ONLY = r"^(projects|estimates)/[^/]+/baselines/[^/]+$"
_INSTALL = "the hosted stores need the hosted extra: uv sync --extra hosted"


class HostedConfigError(ValueError):
    """The hosted stores cannot be opened as configured (the message says what to change)."""


# -- configuration ------------------------------------------------------------------------------

ENV_STORE = "BUILDMETRIC_STORE"
_ENV = {
    "database_url": "BUILDMETRIC_DATABASE_URL",
    "admin_url": "BUILDMETRIC_DATABASE_ADMIN_URL",
    "schema": "BUILDMETRIC_DATABASE_SCHEMA",
    "s3_endpoint": "BUILDMETRIC_S3_ENDPOINT",
    "s3_bucket": "BUILDMETRIC_S3_BUCKET",
    "s3_key_id": "BUILDMETRIC_S3_ACCESS_KEY_ID",
    "s3_secret": "BUILDMETRIC_S3_SECRET_ACCESS_KEY",
    "s3_region": "BUILDMETRIC_S3_REGION",
    "s3_prefix": "BUILDMETRIC_S3_PREFIX",
}
_REQUIRED = ("database_url", "s3_endpoint", "s3_bucket", "s3_key_id", "s3_secret")


def store_mode(given: str | None, env: Mapping[str, str] = os.environ) -> str:
    """``local`` (the data folder) or ``hosted``: as given (``--store``), else
    ``BUILDMETRIC_STORE``, else local. Never chosen from anything else."""
    mode = (given or env.get(ENV_STORE, "") or "local").strip().lower()
    if mode not in ("local", "hosted"):
        raise HostedConfigError(f"{ENV_STORE} is 'local' or 'hosted', not {mode!r}")
    return mode


@dataclass(frozen=True)
class HostedConfig:
    database_url: str = field(repr=False)
    s3_endpoint: str
    s3_bucket: str
    s3_key_id: str
    s3_secret: str = field(repr=False)
    admin_url: str | None = field(default=None, repr=False)
    schema: str = "buildmetric"
    s3_region: str = "auto"
    s3_prefix: str = ""

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> HostedConfig:
        values = {k: (env.get(v) or "").strip() for k, v in _ENV.items()}
        missing = [_ENV[k] for k in _REQUIRED if not values[k]]
        if missing:
            raise HostedConfigError(f"the hosted stores need {', '.join(missing)}")
        config = cls(
            database_url=values["database_url"],
            s3_endpoint=values["s3_endpoint"],
            s3_bucket=values["s3_bucket"],
            s3_key_id=values["s3_key_id"],
            s3_secret=values["s3_secret"],
            admin_url=values["admin_url"] or None,
            schema=values["schema"] or "buildmetric",
            s3_region=values["s3_region"] or "auto",
            s3_prefix=values["s3_prefix"],
        )
        config.check()
        return config

    def check(self) -> None:
        """HostedConfigError naming what is wrong; nothing is connected to."""
        schema_name(self.schema)
        connection_params(self.database_url)
        if self.admin_url:
            connection_params(self.admin_url)
        if self.s3_prefix:
            check_key(self.s3_prefix)
        endpoint = urllib.parse.urlsplit(self.s3_endpoint)
        if endpoint.scheme not in ("https", "http") or not endpoint.hostname:
            raise HostedConfigError(f"{_ENV['s3_endpoint']} is not an http(s) address")
        if endpoint.scheme == "http" and not _is_loopback(endpoint.hostname):
            raise HostedConfigError(
                f"{_ENV['s3_endpoint']} must be https (keys and drawings would cross the network "
                "unencrypted); plain http only for a server on this computer"
            )

    def describe(self) -> str:
        """Where the stores are, without a password or a key."""
        prefix = f"/{self.s3_prefix}" if self.s3_prefix else ""
        return (
            f"records in PostgreSQL {describe_url(self.database_url)} (schema {self.schema}); "
            f"files in bucket {self.s3_bucket}{prefix} at {self.s3_endpoint}"
        )


def schema_name(name: str) -> str:
    if not _IDENTIFIER.fullmatch(name or ""):
        raise HostedConfigError(
            f"not a schema name BuildMetric uses: {name!r} (lower-case letters, digits, _)"
        )
    return name


def connection_params(url: str) -> dict[str, Any]:
    """pg8000's connection arguments from a ``postgresql://`` URL. TLS with the certificate
    checked (``sslmode`` require, verify-ca or verify-full: all check it, unlike libpq's
    require); none only with ``sslmode=disable``. Any other parameter is refused, not ignored."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("postgresql", "postgres"):
        raise HostedConfigError("the database URL starts postgresql://")
    try:
        port = parts.port or 5432
    except ValueError as exc:
        raise HostedConfigError("the database URL has a port that is not a number") from exc
    if not parts.hostname or not parts.username:
        raise HostedConfigError("the database URL names a host and a user")
    query = urllib.parse.parse_qs(parts.query, keep_blank_values=True)
    allowed = {"sslmode", "sslrootcert", "channel_binding", "application_name", "connect_timeout"}
    unknown = sorted(set(query) - allowed)
    if unknown:
        raise HostedConfigError(
            f"the database URL has {', '.join(unknown)}, which BuildMetric does not use: "
            "remove it (allowed: " + ", ".join(sorted(allowed)) + ")"
        )
    one = {k: v[-1] for k, v in query.items()}
    sslmode = one.get("sslmode", "verify-full")
    if sslmode == "disable":
        if one.get("channel_binding") == "require":
            raise HostedConfigError("channel_binding=require needs TLS, not sslmode=disable")
        context: ssl.SSLContext | bool = False
    elif sslmode in ("require", "verify-ca", "verify-full"):
        context = ssl.create_default_context(cafile=one.get("sslrootcert") or None)
    else:
        raise HostedConfigError(
            f"sslmode={sslmode} could fall back to an unencrypted connection or skip the "
            "certificate: use sslmode=require (checked) or sslmode=disable (this computer only)"
        )
    timeout = SOCKET_TIMEOUT_S
    if "connect_timeout" in one:
        try:
            timeout = max(1.0, float(one["connect_timeout"]))
        except ValueError as exc:
            raise HostedConfigError("connect_timeout is a number of seconds") from exc
    return {
        "user": urllib.parse.unquote(parts.username),
        "password": urllib.parse.unquote(parts.password) if parts.password is not None else None,
        "host": parts.hostname,
        "port": port,
        "database": urllib.parse.unquote(parts.path.lstrip("/")) or None,
        "ssl_context": context,
        "timeout": timeout,
        "application_name": one.get("application_name") or "buildmetric",
    }


def describe_url(url: str) -> str:
    """``user@host:port/database``, never the password."""
    parts = urllib.parse.urlsplit(url)
    user = urllib.parse.unquote(parts.username or "")
    database = urllib.parse.unquote(parts.path.lstrip("/"))
    return f"{user}@{parts.hostname}:{parts.port or 5432}/{database}"


def _is_loopback(host: str) -> bool:
    return host in ("localhost", "127.0.0.1", "::1") or host.startswith("127.")


def is_pooled_database_url(url: str) -> bool:
    """Whether a database URL appears to name a connection pooler (such as Neon's ``-pooler``
    endpoint) rather than a direct PostgreSQL host."""
    host = (urllib.parse.urlsplit(url).hostname or "").strip().lower()
    if not host:
        return False
    first = host.split(".", 1)[0]
    return "-pooler." in host or first.endswith("-pooler") or "pgbouncer" in host.split(".")


# -- PostgreSQL ---------------------------------------------------------------------------------


def _import_pg8000() -> Any:
    try:
        import pg8000.native
    except ImportError as exc:  # pragma: no cover - the default install has no extra
        raise HostedConfigError(_INSTALL) from exc
    return pg8000.native


class Database:
    """A few connections to one database, reused. Thread-safe; at most ``size`` at once."""

    def __init__(
        self,
        url: str,
        *,
        size: int = POOL_SIZE,
        idle_check_s: float = IDLE_CHECK_S,
        wait_s: float = POOL_WAIT_S,
    ) -> None:
        self._params = connection_params(url)
        self.where = describe_url(url)
        self._idle: list[tuple[Any, float]] = []
        self._lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(size)
        self.idle_check_s = idle_check_s
        self.wait_s = wait_s
        self._native = _import_pg8000()

    def _connect(self) -> Any:
        connection = self._native.Connection(**self._params)
        try:
            connection.run(f"SET statement_timeout = {int(STATEMENT_TIMEOUT_MS)}")
        except BaseException:
            _close(connection)
            raise
        return connection

    def _checkout(self) -> Any:
        while True:
            with self._lock:
                item = self._idle.pop() if self._idle else None
            if item is None:
                return self._connect()
            connection, used = item
            if time.monotonic() - used <= self.idle_check_s:
                return connection
            try:
                connection.run("SELECT 1")
                return connection
            except Exception:  # suspended or restarted server: the next one, or a new one
                _close(connection)

    @contextmanager
    def connection(self) -> Iterator[Any]:
        """A connection for the ``with`` block. One that raised is closed, never reused."""
        if not self._slots.acquire(timeout=self.wait_s):
            raise TimeoutError(f"no free connection to {self.where} after {self.wait_s:g} s")
        try:
            connection = self._checkout()
            try:
                yield connection
            except BaseException:
                _close(connection)
                raise
            with self._lock:
                self._idle.append((connection, time.monotonic()))
        finally:
            self._slots.release()

    def run(self, sql: str, **params: Any) -> list[list[Any]]:
        with self.connection() as connection:
            return connection.run(sql, **params)

    def count(self, sql: str, **params: Any) -> int:
        """The number of rows the statement changed."""
        with self.connection() as connection:
            connection.run(sql, **params)
            return connection.row_count

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        with self.connection() as connection:
            connection.run("START TRANSACTION")
            try:
                yield connection
            except BaseException:
                with suppress(Exception):  # the connection is closed anyway
                    connection.run("ROLLBACK")
                raise
            connection.run("COMMIT")

    def close(self) -> None:
        with self._lock:
            idle, self._idle = self._idle, []
        for connection, _ in idle:
            _close(connection)


def _close(connection: Any) -> None:
    with suppress(Exception):
        connection.close()


_SCHEMA_SQL = """
CREATE SCHEMA IF NOT EXISTS "@S@";
CREATE TABLE IF NOT EXISTS "@S@".bm_schema (
    one boolean PRIMARY KEY DEFAULT true CHECK (one),
    version integer NOT NULL
);
CREATE TABLE IF NOT EXISTS "@S@".bm_objects (
    key text COLLATE "C" PRIMARY KEY
        CHECK (key ~ '@KEY@' AND key !~ '@APPEND@'),
    data bytea NOT NULL,
    modified timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS "@S@".bm_lines (
    key text COLLATE "C" NOT NULL CHECK (key ~ '@KEY@' AND key ~ '@APPEND@'),
    seq bigint GENERATED ALWAYS AS IDENTITY,
    data bytea NOT NULL,
    at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (key, seq)
);
CREATE OR REPLACE FUNCTION "@S@".bm_lines_only_grow() RETURNS trigger
LANGUAGE plpgsql AS $bm$
BEGIN
    RAISE EXCEPTION 'BuildMetric: an audit log only grows (% refused)', TG_OP
        USING ERRCODE = 'insufficient_privilege';
END
$bm$;
CREATE OR REPLACE FUNCTION "@S@".bm_objects_keep_baselines() RETURNS trigger
LANGUAGE plpgsql AS $bm$
BEGIN
    IF TG_OP = 'TRUNCATE' THEN
        RAISE EXCEPTION 'BuildMetric: the records are never truncated'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF OLD.key ~ '@CREATE@' OR (TG_OP = 'UPDATE' AND NEW.key ~ '@CREATE@') THEN
        RAISE EXCEPTION 'BuildMetric: % is a baseline, written once (% refused)', OLD.key, TG_OP
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END
$bm$;
CREATE OR REPLACE TRIGGER bm_lines_only_grow
    BEFORE UPDATE OR DELETE ON "@S@".bm_lines
    FOR EACH ROW EXECUTE FUNCTION "@S@".bm_lines_only_grow();
CREATE OR REPLACE TRIGGER bm_lines_never_truncated
    BEFORE TRUNCATE ON "@S@".bm_lines
    FOR EACH STATEMENT EXECUTE FUNCTION "@S@".bm_lines_only_grow();
CREATE OR REPLACE TRIGGER bm_objects_keep_baselines
    BEFORE UPDATE OR DELETE ON "@S@".bm_objects
    FOR EACH ROW EXECUTE FUNCTION "@S@".bm_objects_keep_baselines();
CREATE OR REPLACE TRIGGER bm_objects_never_truncated
    BEFORE TRUNCATE ON "@S@".bm_objects
    FOR EACH STATEMENT EXECUTE FUNCTION "@S@".bm_objects_keep_baselines();
ALTER TABLE "@S@".bm_lines ENABLE TRIGGER bm_lines_only_grow;
ALTER TABLE "@S@".bm_lines ENABLE TRIGGER bm_lines_never_truncated;
ALTER TABLE "@S@".bm_objects ENABLE TRIGGER bm_objects_keep_baselines;
ALTER TABLE "@S@".bm_objects ENABLE TRIGGER bm_objects_never_truncated;
INSERT INTO "@S@".bm_schema (version) VALUES (@VERSION@) ON CONFLICT (one) DO NOTHING;
"""

_GRANTS_SQL = """
GRANT USAGE ON SCHEMA "@S@" TO "@R@";
REVOKE CREATE ON SCHEMA "@S@" FROM "@R@";
GRANT SELECT ON "@S@".bm_schema TO "@R@";
GRANT SELECT, INSERT, UPDATE, DELETE ON "@S@".bm_objects TO "@R@";
REVOKE TRUNCATE, REFERENCES, TRIGGER ON "@S@".bm_objects FROM "@R@";
GRANT SELECT, INSERT ON "@S@".bm_lines TO "@R@";
REVOKE UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER ON "@S@".bm_lines FROM "@R@";
"""


def _sql(template: str, schema: str, role: str | None = None) -> str:
    out = (
        template.replace("@S@", schema_name(schema))
        .replace("@KEY@", _SQL_KEY)
        .replace("@APPEND@", _SQL_APPEND_ONLY)
        .replace("@CREATE@", _SQL_CREATE_ONLY)
        .replace("@VERSION@", str(SCHEMA_VERSION))
    )
    if role is not None:
        out = out.replace("@R@", role)
    return out


def init_schema(db: Database, schema: str = "buildmetric", app_role: str | None = None) -> str:
    """Creates the tables, rules and triggers (or brings them up to date; running it again
    changes nothing), as the role that will own them. With ``app_role``, that role (the one the
    app signs in as) is given only what the app needs. Returns what was done."""
    schema_name(schema)
    if app_role is not None and not _IDENTIFIER.fullmatch(app_role):
        raise HostedConfigError(f"not a role name BuildMetric uses: {app_role!r}")
    with db.transaction() as connection:
        version = int(connection.run("SHOW server_version_num")[0][0])
        if version < MIN_SERVER_VERSION:
            raise HostedConfigError(f"BuildMetric needs PostgreSQL 14 or later (this is {version})")
        connection.run("SELECT pg_advisory_xact_lock(hashtext(:name))", name=f"bm:{schema}")
        found = _stored_version(connection, schema)
        if found is not None and found > SCHEMA_VERSION:
            raise HostedConfigError(
                f"schema {schema} is at version {found}, written by a later BuildMetric"
            )
        me = connection.run("SELECT current_user")[0][0]
        if app_role is not None:
            if app_role == me:
                raise HostedConfigError(
                    f"the app role is {me}, the role running this: with one role, leave the "
                    "app role out"
                )
            if not connection.run("SELECT 1 FROM pg_roles WHERE rolname = :r", r=app_role):
                raise HostedConfigError(f"there is no role {app_role} in this database")
        connection.run(_sql(_SCHEMA_SQL, schema))
        if app_role is not None:
            connection.run(_sql(_GRANTS_SQL, schema, app_role))
    made = "created" if found is None else "up to date"
    roles = f"owned by {me}, the app signing in as {app_role}" if app_role else f"one role, {me}"
    return f"schema {schema} {made} (version {SCHEMA_VERSION}; {roles})"


def _stored_version(connection: Any, schema: str) -> int | None:
    exists = connection.run(
        "SELECT 1 FROM pg_tables WHERE schemaname = :s AND tablename = 'bm_schema'", s=schema
    )
    if not exists:
        return None
    rows = connection.run(f'SELECT version FROM "{schema}".bm_schema')
    return int(rows[0][0]) if rows else None


def check_schema(db: Database, schema: str) -> None:
    """HostedConfigError unless the schema is there at this version (``storage init``)."""
    with db.connection() as connection:
        found = _stored_version(connection, schema_name(schema))
    if found is None:
        raise HostedConfigError(
            f"schema {schema} is not in {db.where}: run `buildmetric storage init` first"
        )
    if found != SCHEMA_VERSION:
        raise HostedConfigError(
            f"schema {schema} is at version {found}; this BuildMetric uses {SCHEMA_VERSION}"
        )


def schema_status(db: Database, schema: str) -> dict[str, Any]:
    """What ``storage check`` reports about the schema, as the role the app signs in as."""
    s = schema_name(schema)
    with db.connection() as connection:
        version = _stored_version(connection, s)
        if version is None:
            return {"version": None}
        me, owner = connection.run(
            "SELECT current_user, (SELECT tableowner FROM pg_tables "
            "WHERE schemaname = :s AND tablename = 'bm_lines')",
            s=s,
        )[0]
        lines = f'"{s}".bm_lines'
        can = {
            what: bool(
                connection.run("SELECT has_table_privilege(current_user, :t, :p)", t=lines, p=what)[
                    0
                ][0]
            )
            for what in ("UPDATE", "DELETE", "TRUNCATE")
        }
        triggers = {
            name: enabled
            for name, enabled in connection.run(
                "SELECT t.tgname, t.tgenabled <> 'D' FROM pg_trigger t "
                "JOIN pg_class c ON c.oid = t.tgrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = :s AND NOT t.tgisinternal",
                s=s,
            )
        }
    return {
        "version": version,
        "role": me,
        "owner": owner,
        "one_role": me == owner,
        "app_may_change_lines": [w for w, ok in can.items() if ok],
        "triggers": triggers,
    }


#: The triggers ``init_schema`` makes; ``storage check`` wants each there and enabled.
TRIGGERS = (
    "bm_lines_never_truncated",
    "bm_lines_only_grow",
    "bm_objects_keep_baselines",
    "bm_objects_never_truncated",
)


class PostgresObjects:
    """Objects as rows of ``bm_objects``, audit logs as rows of ``bm_lines`` (one per append)."""

    def __init__(self, db: Database, schema: str = "buildmetric") -> None:
        self.db = db
        self.schema = schema_name(schema)
        self._objects = f'"{schema}".bm_objects'
        self._lines = f'"{schema}".bm_lines'

    def _table(self, key: str) -> str:
        return self._lines if APPEND_ONLY.fullmatch(key) else self._objects

    def get(self, key: str) -> bytes | None:
        if APPEND_ONLY.fullmatch(check_key(key)):
            rows = self.db.run(
                f"SELECT string_agg(data, CAST('' AS bytea) ORDER BY seq) FROM {self._lines} "
                "WHERE key = :k",
                k=key,
            )
        else:
            rows = self.db.run(f"SELECT data FROM {self._objects} WHERE key = :k", k=key)
        return bytes(rows[0][0]) if rows and rows[0][0] is not None else None

    def exists(self, key: str) -> bool:
        table = self._table(check_key(key))
        rows = self.db.run(f"SELECT EXISTS (SELECT 1 FROM {table} WHERE key = :k)", k=key)
        return bool(rows[0][0])

    def put(self, key: str, data: bytes) -> None:
        self.db.run(
            f"INSERT INTO {self._objects} (key, data) VALUES (:k, :d) ON CONFLICT (key) DO "
            "UPDATE SET data = EXCLUDED.data, modified = clock_timestamp()",
            k=check_write(key, "put"),
            d=bytes(data),
        )

    def create(self, key: str, data: bytes) -> bool:
        written = self.db.count(
            f"INSERT INTO {self._objects} (key, data) VALUES (:k, :d) ON CONFLICT (key) DO NOTHING",
            k=check_write(key, "create"),
            d=bytes(data),
        )
        return written == 1

    def append(self, key: str, data: bytes) -> None:
        self.db.run(
            f"INSERT INTO {self._lines} (key, data) VALUES (:k, :d)",
            k=check_write(key, "append"),
            d=bytes(data),
        )

    def delete(self, key: str) -> None:
        self.db.run(f"DELETE FROM {self._objects} WHERE key = :k", k=check_write(key, "delete"))

    def delete_prefix(self, prefix: str) -> None:
        lo, hi = _range(prefix)
        keys = [
            row[0]
            for row in self.db.run(
                f"SELECT key FROM {self._objects} WHERE key >= :lo AND key < :hi UNION ALL "
                f"SELECT DISTINCT key FROM {self._lines} WHERE key >= :lo AND key < :hi",
                lo=lo,
                hi=hi,
            )
        ]
        check_prefix_delete(prefix, keys)
        # One statement: a baseline written meanwhile makes the trigger refuse all of it.
        self.db.run(f"DELETE FROM {self._objects} WHERE key >= :lo AND key < :hi", lo=lo, hi=hi)

    def move(self, src: str, dst: str) -> None:
        check_write(src, "move")
        check_write(dst, "move")
        if src == dst:
            if not self.exists(src):
                raise FileNotFoundError(src)
            return
        moved = self.db.count(
            f"WITH gone AS (DELETE FROM {self._objects} WHERE key = :src "
            "RETURNING data, modified) "
            f"INSERT INTO {self._objects} (key, data, modified) "
            "SELECT :dst, data, modified FROM gone ON CONFLICT (key) DO UPDATE "
            "SET data = EXCLUDED.data, modified = EXCLUDED.modified",
            src=src,
            dst=dst,
        )
        if moved != 1:
            raise FileNotFoundError(src)

    def files(self, prefix: str) -> list[ObjectInfo]:
        lo, hi = _range(prefix)
        n = len(prefix) + 2
        rows = self.db.run(
            "SELECT substr(key, :n), octet_length(data), extract(epoch FROM modified) "
            f"FROM {self._objects} "
            "WHERE key >= :lo AND key < :hi AND strpos(substr(key, :n), '/') = 0 "
            "UNION ALL "
            "SELECT substr(key, :n), sum(octet_length(data)), extract(epoch FROM max(at)) "
            f"FROM {self._lines} "
            "WHERE key >= :lo AND key < :hi AND strpos(substr(key, :n), '/') = 0 GROUP BY key",
            lo=lo,
            hi=hi,
            n=n,
        )
        return sorted(
            (ObjectInfo(name, int(size), float(modified)) for name, size, modified in rows),
            key=lambda info: info.name,
        )

    def folders(self, prefix: str) -> list[str]:
        lo, hi = _range(prefix)
        n = len(prefix) + 2
        rows = self.db.run(
            "SELECT DISTINCT split_part(substr(key, :n), '/', 1) FROM ("
            f"SELECT key FROM {self._objects} WHERE key >= :lo AND key < :hi UNION ALL "
            f"SELECT key FROM {self._lines} WHERE key >= :lo AND key < :hi) AS k "
            "WHERE strpos(substr(key, :n), '/') > 0",
            lo=lo,
            hi=hi,
            n=n,
        )
        return sorted(row[0] for row in rows)

    def local_file(self, key: str) -> AbstractContextManager[Path]:
        data = self.get(key)
        if data is None:
            raise FileNotFoundError(key)
        return temporary_copy(key, data)

    def ready(self) -> bool:
        rows = self.db.run(f'SELECT version FROM "{self.schema}".bm_schema WHERE one')
        return bool(rows and int(rows[0][0]) == SCHEMA_VERSION)

    def digest(self, key: str) -> tuple[int, str] | None:
        """(size, SHA-256) of the object as the database computes them, or None when missing:
        checks a copy without trusting the bytes read back."""
        if APPEND_ONLY.fullmatch(check_key(key)):
            rows = self.db.run(
                "SELECT sum(octet_length(data)), "
                "encode(sha256(string_agg(data, CAST('' AS bytea) ORDER BY seq)), 'hex') "
                f"FROM {self._lines} WHERE key = :k",
                k=key,
            )
        else:
            rows = self.db.run(
                f"SELECT octet_length(data), encode(sha256(data), 'hex') FROM {self._objects} "
                "WHERE key = :k",
                k=key,
            )
        if not rows or rows[0][0] is None:
            return None
        return int(rows[0][0]), str(rows[0][1])


def _range(prefix: str) -> tuple[str, str]:
    """Keys under ``prefix/`` are those from ``prefix/`` to ``prefix0`` ("0" follows "/"), in the
    byte order of the keys' "C" collation, which an index can scan."""
    check_key(prefix)
    return prefix + "/", prefix + "0"


# -- S3 -------------------------------------------------------------------------------------------


class Bucket:
    """One S3 client for a bucket, shared by the stores on it (boto3 clients are thread-safe)."""

    def __init__(
        self, *, endpoint: str, name: str, key_id: str, secret: str, region: str = "auto"
    ) -> None:
        try:
            import boto3
            from botocore.config import Config
        except ImportError as exc:  # pragma: no cover - the default install has no extra
            raise HostedConfigError(_INSTALL) from exc
        session = boto3.session.Session(
            aws_access_key_id=key_id, aws_secret_access_key=secret, region_name=region
        )
        self.client = session.client(
            "s3",
            endpoint_url=endpoint,
            config=Config(
                s3={"addressing_style": "path"},
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
                retries={"mode": "standard", "max_attempts": 4},
                connect_timeout=10,
                read_timeout=60,
                max_pool_connections=20,
            ),
        )
        self.name = name
        self.endpoint = endpoint.rstrip("/")

    @classmethod
    def from_config(cls, config: HostedConfig) -> Bucket:
        return cls(
            endpoint=config.s3_endpoint,
            name=config.s3_bucket,
            key_id=config.s3_key_id,
            secret=config.s3_secret,
            region=config.s3_region,
        )

    def exists(self) -> bool:
        try:
            self.client.head_bucket(Bucket=self.name)
            return True
        except Exception as exc:
            if _status(exc) == 404:
                return False
            raise

    def create(self) -> None:
        self.client.create_bucket(Bucket=self.name)


def _code(exc: BaseException) -> str:
    response = getattr(exc, "response", None) or {}
    return str(response.get("Error", {}).get("Code", ""))


def _status(exc: BaseException) -> int:
    response = getattr(exc, "response", None) or {}
    return int(response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0) or 0)


def _missing(exc: BaseException) -> bool:
    return _status(exc) == 404 or _code(exc) in ("NoSuchKey", "404", "NotFound")


def _conflict(exc: BaseException) -> bool:
    """A conditional write refused: the object is not as the write expected (412), or another
    conditional write to it is under way (409)."""
    return _status(exc) in (409, 412) or _code(exc) in (
        "PreconditionFailed",
        "ConditionalRequestConflict",
    )


class S3Objects:
    """Objects as the bucket's objects named ``<prefix>/<key>`` (or ``<key>``)."""

    #: Conditional rewrites of one object at once before ``append`` gives up.
    APPEND_ATTEMPTS = 60

    def __init__(self, bucket: Bucket, prefix: str = "") -> None:
        self.bucket = bucket
        self.prefix = check_key(prefix) + "/" if prefix else ""
        self._s3 = bucket.client
        self._name = bucket.name

    def _k(self, key: str) -> str:
        return self.prefix + key

    def _read(self, key: str) -> tuple[bytes, str] | None:
        try:
            response = self._s3.get_object(Bucket=self._name, Key=self._k(key))
        except Exception as exc:
            if _missing(exc):
                return None
            raise
        return response["Body"].read(), response["ETag"]

    def get(self, key: str) -> bytes | None:
        found = self._read(check_key(key))
        return found[0] if found else None

    def exists(self, key: str) -> bool:
        try:
            self._s3.head_object(Bucket=self._name, Key=self._k(check_key(key)))
            return True
        except Exception as exc:
            if _missing(exc):
                return False
            raise

    def put(self, key: str, data: bytes) -> None:
        self._s3.put_object(
            Bucket=self._name, Key=self._k(check_write(key, "put")), Body=bytes(data)
        )

    def create(self, key: str, data: bytes) -> bool:
        target = self._k(check_write(key, "create"))
        for attempt in range(20):
            try:
                self._s3.put_object(
                    Bucket=self._name, Key=target, Body=bytes(data), IfNoneMatch="*"
                )
                return True
            except Exception as exc:
                if _status(exc) == 412 or _code(exc) == "PreconditionFailed":
                    return False
                if not _conflict(exc):
                    raise
                time.sleep(0.02 * (attempt + 1))  # another create of it is under way
        return False if self.exists(key) else self.create(key, data)  # pragma: no cover

    def append(self, key: str, data: bytes) -> None:
        target = self._k(check_write(key, "append"))
        for attempt in range(self.APPEND_ATTEMPTS):
            found = self._read(key)
            try:
                if found is None:
                    self._s3.put_object(
                        Bucket=self._name, Key=target, Body=bytes(data), IfNoneMatch="*"
                    )
                else:
                    old, etag = found
                    self._s3.put_object(
                        Bucket=self._name, Key=target, Body=old + bytes(data), IfMatch=etag
                    )
                return
            except Exception as exc:
                if not _conflict(exc):
                    raise
                time.sleep(0.005 * (attempt % 10 + 1))  # another append won: read it again
        raise TimeoutError(f"{key}: {self.APPEND_ATTEMPTS} appends at once, this one not written")

    def delete(self, key: str) -> None:
        self._s3.delete_object(Bucket=self._name, Key=self._k(check_write(key, "delete")))

    def _all(self, prefix: str) -> list[str]:
        """Every key under ``prefix/``, at any depth."""
        start = self._k(check_key(prefix)) + "/"
        keys = []
        for page in self._s3.get_paginator("list_objects_v2").paginate(
            Bucket=self._name, Prefix=start
        ):
            keys += [item["Key"][len(self.prefix) :] for item in page.get("Contents", [])]
        return keys

    def delete_prefix(self, prefix: str) -> None:
        keys = self._all(prefix)
        check_prefix_delete(prefix, keys)
        # One request per object: DeleteObjects needs a checksum some servers refuse.
        for key in keys:
            self._s3.delete_object(Bucket=self._name, Key=self._k(key))

    def move(self, src: str, dst: str) -> None:
        check_write(src, "move")
        check_write(dst, "move")
        if src == dst:
            if not self.exists(src):
                raise FileNotFoundError(src)
            return
        try:
            self._s3.copy_object(
                Bucket=self._name,
                Key=self._k(dst),
                CopySource={"Bucket": self._name, "Key": self._k(src)},
            )
        except Exception as exc:
            if _missing(exc):
                raise FileNotFoundError(src) from exc
            raise
        self._s3.delete_object(Bucket=self._name, Key=self._k(src))

    def _level(self, prefix: str) -> tuple[list[dict[str, Any]], list[str]]:
        start = self._k(check_key(prefix)) + "/"
        contents: list[dict[str, Any]] = []
        folders: list[str] = []
        for page in self._s3.get_paginator("list_objects_v2").paginate(
            Bucket=self._name, Prefix=start, Delimiter="/"
        ):
            contents += page.get("Contents", [])
            folders += [p["Prefix"][len(start) : -1] for p in page.get("CommonPrefixes", [])]
        return [dict(c, Name=c["Key"][len(start) :]) for c in contents], folders

    def files(self, prefix: str) -> list[ObjectInfo]:
        contents, _ = self._level(prefix)
        return sorted(
            (
                ObjectInfo(c["Name"], int(c["Size"]), c["LastModified"].timestamp())
                for c in contents
                if c["Name"]
            ),
            key=lambda info: info.name,
        )

    def folders(self, prefix: str) -> list[str]:
        return sorted(name for name in self._level(prefix)[1] if name)

    def local_file(self, key: str) -> AbstractContextManager[Path]:
        data = self.get(key)
        if data is None:
            raise FileNotFoundError(key)
        return temporary_copy(key, data)

    def ready(self) -> bool:
        return self.bucket.exists()


def anonymous_read_refused(bucket: Bucket, key: str) -> bool:
    """Whether the bucket refuses to give an object to a request that is not signed."""
    url = f"{bucket.endpoint}/{urllib.parse.quote(bucket.name)}/{urllib.parse.quote(key)}"
    try:
        with urllib.request.urlopen(url, timeout=15):
            return False
    except urllib.error.HTTPError as exc:
        return exc.code in (400, 401, 403)


# -- setting up and checking (``buildmetric storage init|check``) ---------------------------------


def init_stores(
    env: Mapping[str, str] = os.environ, *, app_role: str | None = None, create_bucket: bool = False
) -> list[str]:
    """``storage init``: the schema made (or brought up to date) as the role that will own it,
    ``BUILDMETRIC_DATABASE_ADMIN_URL`` (else ``BUILDMETRIC_DATABASE_URL``: one role); with
    ``create_bucket``, the bucket too. Returns what was done."""
    admin = (env.get(_ENV["admin_url"]) or "").strip()
    app_url = (env.get(_ENV["database_url"]) or "").strip()
    url = admin or app_url
    if not url:
        raise HostedConfigError(
            f"storage init needs {_ENV['admin_url']} (the role that will own the tables) or "
            f"{_ENV['database_url']} (one role for both)"
        )
    schema = schema_name((env.get(_ENV["schema"]) or "").strip() or "buildmetric")
    owner = connection_params(url)["user"]
    app_user = connection_params(app_url)["user"] if app_url else None
    done = []
    if app_role is None and app_user is not None and app_user != owner:
        raise HostedConfigError(
            f"{_ENV['database_url']} signs in as {app_user}, not {owner}, who will own the "
            f"tables: give --app-role {app_user}, so that it gets what the app needs"
        )
    if app_role is not None and app_user is not None and app_user != app_role:
        done.append(
            f"note: {_ENV['database_url']} signs in as {app_user}, not {app_role}: the app can "
            f"use the tables only if {app_user} is a member of {app_role}"
        )
    db = Database(url, size=1)
    try:
        done.insert(0, init_schema(db, schema, app_role))
    finally:
        db.close()
    if create_bucket:
        config = HostedConfig.from_env(env)
        bucket = Bucket.from_config(config)
        if bucket.exists():
            done.append(f"bucket {config.s3_bucket} is there already")
        else:
            bucket.create()
            done.append(f"bucket {config.s3_bucket} created")
    return done


def check_stores(config: HostedConfig) -> tuple[list[str], list[str]]:
    """``storage check``, signed in as the app is: the schema, its rules and the app role's
    privileges; the bucket written, read, conditionally written and read without signing (a
    probe object, deleted after). Returns (what is in order, problems)."""
    found: list[str] = []
    problems: list[str] = []
    if is_pooled_database_url(config.database_url) or bool(
        config.admin_url and is_pooled_database_url(config.admin_url)
    ):
        found.append(
            "note: the database host looks like a connection pooler (-pooler): use a direct "
            "connection URL instead so advisory locks and session settings work reliably"
        )
    db = Database(config.database_url, size=1)
    try:
        status = schema_status(db, config.schema)
    finally:
        db.close()
    if status["version"] is None:
        problems.append(
            f"schema {config.schema} is not in {describe_url(config.database_url)}: run "
            "`buildmetric storage init` first"
        )
    else:
        if status["version"] != SCHEMA_VERSION:
            problems.append(
                f"schema {config.schema} is at version {status['version']}; this BuildMetric "
                f"uses {SCHEMA_VERSION}"
            )
        found.append(
            f"schema {config.schema} (version {status['version']}): the tables are owned by "
            f"{status['owner']}, the app signs in as {status['role']}"
        )
        triggers = status["triggers"]
        bad = [f"trigger {t} is missing" for t in TRIGGERS if t not in triggers]
        bad += [f"trigger {t} is disabled" for t in TRIGGERS if triggers.get(t) is False]
        problems += bad
        if not bad:
            found.append(
                "its triggers are there and enabled: audit lines and baselines are never changed "
                "or removed"
            )
        if status["one_role"]:
            found.append(
                "note: one role owns the tables and runs the app. The triggers still refuse to "
                "change an audit line or a baseline, but that role could drop them; with two "
                "roles (`storage init --app-role`), the app's could not"
            )
        elif status["app_may_change_lines"]:
            problems.append(
                f"the app's role {status['role']} may "
                f"{', '.join(status['app_may_change_lines']).lower()} audit lines: run "
                f"`buildmetric storage init --app-role {status['role']}` as the owner again"
            )
        else:
            found.append("the app's role may only read and add audit lines")
    bucket = Bucket.from_config(config)
    if not bucket.exists():
        problems.append(
            f"there is no bucket {config.s3_bucket} at {config.s3_endpoint}: create it, or run "
            "`buildmetric storage init --create-bucket`"
        )
        return found, problems
    objects = S3Objects(bucket, config.s3_prefix)
    key = f"_buildmetric_check/{secrets.token_hex(8)}.txt"
    data = b"BuildMetric storage check: this object is deleted at once\n"
    objects.put(key, data)
    try:
        if objects.get(key) != data:
            problems.append("the bucket gave back other bytes than were written")
        elif objects.create(key, b"written over"):
            problems.append(
                "the bucket wrote over an object a conditional write (If-None-Match) should have "
                "kept: it cannot keep a baseline from being written over"
            )
        else:
            found.append(f"bucket {config.s3_bucket}: written, read back, conditional writes kept")
        if anonymous_read_refused(bucket, objects.prefix + key):
            found.append(
                "the bucket refuses to give an object to a request that is not signed (a public "
                "domain set on the bucket, such as R2's r2.dev, is not seen here: keep it off)"
            )
        else:
            problems.append(
                f"bucket {config.s3_bucket} gives objects to anyone who asks: make it private"
            )
    finally:
        objects.delete(key)
    return found, problems


def service_error(exc: BaseException) -> str | None:
    """One line about a failure reaching the database or the bucket, in the servers' own words
    (never a password or a key); None for any other error, which is BuildMetric's own."""
    module = (type(exc).__module__ or "").split(".")[0]
    if module == "pg8000":
        info = exc.args[0] if exc.args and isinstance(exc.args[0], dict) else None
        if info is not None:
            return f"PostgreSQL: {info.get('M', '')} ({info.get('C', '')})"
        return f"PostgreSQL: {exc}"
    if module in ("botocore", "boto3", "s3transfer"):
        return f"the bucket: {exc}"
    if isinstance(exc, OSError | TimeoutError):
        return f"cannot reach the server: {exc}"
    return None


# -- opening the stores ---------------------------------------------------------------------------


def hosted_store(config: HostedConfig) -> Any:
    """The project store on PostgreSQL and the bucket, after checking the schema is there."""
    from buildmetric.app.store import Store

    db = Database(config.database_url)
    check_schema(db, config.schema)
    bucket = Bucket.from_config(config)
    return Store(docs=PostgresObjects(db, config.schema), blobs=S3Objects(bucket, config.s3_prefix))


def open_store(
    data: Path, mode: str | None = None, env: Mapping[str, str] = os.environ
) -> tuple[Any, str]:
    """The project store the command line and the app use, and where it keeps things: the
    data folder, or the hosted stores (``BUILDMETRIC_STORE=hosted`` or ``--store hosted``)."""
    from buildmetric.app.store import Store

    if store_mode(mode, env) == "local":
        return Store(data), f"projects in {data.resolve()}"
    config = HostedConfig.from_env(env)
    return hosted_store(config), config.describe()
