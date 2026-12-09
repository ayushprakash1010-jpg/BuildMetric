"""The hosted test stack (``deploy/hosted-test/compose.yaml``, M10d): stores on PostgreSQL and an
S3 server, each in a schema or a key prefix of its own, all removed at the end of the session.

Used when the ``BUILDMETRIC_TEST_*`` settings are in the environment, or with
``BUILDMETRIC_TEST_STORE=hosted`` (which reads ``deploy/hosted-test/test.env`` for those not set),
and the hosted extra is installed. Otherwise the tests that need it are skipped.
"""

from __future__ import annotations

import itertools
import os
import secrets
import threading
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / "deploy" / "hosted-test" / "test.env"

OWNER = "BUILDMETRIC_TEST_DATABASE_URL"
APP = "BUILDMETRIC_TEST_DATABASE_APP_URL"
SINGLE = "BUILDMETRIC_TEST_DATABASE_SINGLE_URL"
S3 = (
    "BUILDMETRIC_TEST_S3_ENDPOINT",
    "BUILDMETRIC_TEST_S3_BUCKET",
    "BUILDMETRIC_TEST_S3_ACCESS_KEY_ID",
    "BUILDMETRIC_TEST_S3_SECRET_ACCESS_KEY",
)
NAMES = (OWNER, APP, SINGLE, *S3)


def settings(read_file: bool) -> dict[str, str] | None:
    """The stack's settings, or None when one is missing."""
    values = {name: os.environ.get(name, "").strip() for name in NAMES}
    if read_file and ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            name, sep, value = line.strip().partition("=")
            if sep and name in values and not values[name]:
                values[name] = value.strip()
    return values if all(values.values()) else None


def extra_installed() -> bool:
    try:
        import boto3  # noqa: F401
        import pg8000  # noqa: F401
    except ImportError:
        return False
    return True


class HostedStack:
    """Opens the stack once; each store it gives is new and empty."""

    def __init__(self, values: dict[str, str]) -> None:
        from buildmetric.app.hosted import Bucket, Database

        self.values = values
        self.owner = Database(values[OWNER], size=4)
        self.app = Database(values[APP], size=10)
        self.single = Database(values[SINGLE], size=4)
        self.app_role = urllib.parse.unquote(urllib.parse.urlsplit(values[APP]).username or "")
        self.bucket = Bucket(
            endpoint=values["BUILDMETRIC_TEST_S3_ENDPOINT"],
            name=values["BUILDMETRIC_TEST_S3_BUCKET"],
            key_id=values["BUILDMETRIC_TEST_S3_ACCESS_KEY_ID"],
            secret=values["BUILDMETRIC_TEST_S3_SECRET_ACCESS_KEY"],
            region="us-east-1",
        )
        if not self.bucket.exists():
            self.bucket.create()
        self.run = secrets.token_hex(3)
        self._count = itertools.count()
        self._lock = threading.Lock()
        self._schemas: list[tuple[object, str]] = []

    def _next(self) -> int:
        with self._lock:
            return next(self._count)

    def schema(self, *, one_role: bool = False) -> tuple[object, str]:
        """A new schema, made by its owner: (the database the app uses for it, its name)."""
        from buildmetric.app.hosted import init_schema

        name = f"bm_t{self.run}_{self._next()}"
        if one_role:
            init_schema(self.single, name)
            used, owner = self.single, self.single
        else:
            init_schema(self.owner, name, app_role=self.app_role)
            used, owner = self.app, self.owner
        with self._lock:
            self._schemas.append((owner, name))
        return used, name

    def postgres(self, *, one_role: bool = False):
        from buildmetric.app.hosted import PostgresObjects

        db, name = self.schema(one_role=one_role)
        return PostgresObjects(db, name)

    def s3(self):
        from buildmetric.app.hosted import S3Objects

        return S3Objects(self.bucket, f"t{self.run}/{self._next()}")

    def store(self):
        from buildmetric.app.store import Store

        return Store(docs=self.postgres(), blobs=self.s3())

    def env(self, *, one_role: bool = False, init: bool = True) -> dict[str, str]:
        """The app's settings (``BUILDMETRIC_*``) for a new schema, made (``init``) or left for
        ``storage init``, and a new key prefix. With two roles, the owner's URL is the admin URL;
        with one, there is none."""
        from buildmetric.app.hosted import init_schema

        name = f"bm_t{self.run}_{self._next()}"
        owner = self.single if one_role else self.owner
        with self._lock:
            self._schemas.append((owner, name))
        if init:
            init_schema(owner, name, None if one_role else self.app_role)
        env = {
            "BUILDMETRIC_DATABASE_URL": self.values[SINGLE if one_role else APP],
            "BUILDMETRIC_DATABASE_SCHEMA": name,
            "BUILDMETRIC_S3_REGION": "us-east-1",
            "BUILDMETRIC_S3_PREFIX": f"t{self.run}/{self._next()}",
        }
        for test_name in S3:  # BUILDMETRIC_TEST_S3_X -> BUILDMETRIC_S3_X
            env[test_name.replace("_TEST_", "_")] = self.values[test_name]
        if not one_role:
            env["BUILDMETRIC_DATABASE_ADMIN_URL"] = self.values[OWNER]
        return env

    def cleanup(self) -> None:
        """Drops every schema made and deletes every object under this run's prefix (as their
        owner, around the rules: these are the tests' own throwaway stores)."""
        for owner, name in self._schemas:
            owner.run(f'DROP SCHEMA IF EXISTS "{name}" CASCADE')
        client, bucket = self.bucket.client, self.bucket.name
        for page in client.get_paginator("list_objects_v2").paginate(
            Bucket=bucket, Prefix=f"t{self.run}/"
        ):
            for item in page.get("Contents", []):
                client.delete_object(Bucket=bucket, Key=item["Key"])
        for db in (self.owner, self.app, self.single):
            db.close()
