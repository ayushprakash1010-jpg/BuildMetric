"""BUILDMETRIC_TEST_STORE runs every app the tests create on other object stores:

    BUILDMETRIC_TEST_STORE=memory uv run pytest                  # memory stores (M10c)
    BUILDMETRIC_TEST_STORE=hosted uv run --extra hosted pytest   # PostgreSQL + S3 (M10d)

With memory, the documents and the files go to two separate memory stores, so a route that
reaches into the data folder behind the store, or a key kept in the wrong store, fails. With
hosted, each app gets a new schema on the test PostgreSQL and a new key prefix on the test S3
server (``deploy/hosted-test/``, started with Docker Compose; ``tests/hosted_env.py``). The AI
settings (``settings.json``) stay a file in the data folder in every mode, as in the app.

Sign-in (M10e): Starlette's TestClient calls itself "testserver" (Host) and "testclient" (its
address). The tests add both to the names taken as this computer, as Django's test runner adds
"testserver" to ALLOWED_HOSTS; ``tests/test_auth.py`` checks the app's own names without them.
Passwords are hashed with a cheap scrypt setting, so that signing in takes milliseconds.

Tesseract: a drawing is read by the OCR program of this computer, if one is installed. The tests
turn it off (``BUILDMETRIC_TESSERACT=off``), so that they read the same everywhere; a test of what
OCR gives puts a stand-in in its place.
"""

import os

import pytest

from buildmetric.app import api, auth
from buildmetric.app.objects import MemoryObjects
from buildmetric.app.store import Store
from buildmetric.drawing import ocr
from tests import hosted_env

STORE_MODE = os.environ.get("BUILDMETRIC_TEST_STORE", "local")
if STORE_MODE not in ("local", "memory", "hosted"):
    raise pytest.UsageError(
        f"BUILDMETRIC_TEST_STORE must be local, memory or hosted, not {STORE_MODE}"
    )

_STACK: list = []  # the hosted stack, opened once when first wanted


def _memory_store(_data_dir: object) -> Store:
    return Store(docs=MemoryObjects(), blobs=MemoryObjects())


def hosted_stack_or_none():
    """The hosted test stack, or None when it is not configured or the extra not installed.
    With BUILDMETRIC_TEST_STORE=hosted, a missing stack stops the run instead."""
    if _STACK:
        return _STACK[0]
    values = hosted_env.settings(read_file=STORE_MODE == "hosted")
    if values is None or not hosted_env.extra_installed():
        if STORE_MODE == "hosted":
            raise pytest.UsageError(
                "BUILDMETRIC_TEST_STORE=hosted needs the hosted extra (uv sync --extra hosted) "
                "and the test stack: docker compose -f deploy/hosted-test/compose.yaml up -d --wait"
            )
        return None
    _STACK.append(hosted_env.HostedStack(values))
    return _STACK[0]


@pytest.fixture(scope="session")
def hosted_stack():
    stack = hosted_stack_or_none()
    if stack is None:
        pytest.skip(
            "the hosted test stack is not configured (BUILDMETRIC_TEST_STORE=hosted, "
            "deploy/hosted-test/)"
        )
    return stack


@pytest.fixture(autouse=True, scope="session")
def _test_client_names():
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(auth, "LOCAL_HOSTS", auth.LOCAL_HOSTS | {"testserver"})
        patch.setattr(auth, "LOCAL_CLIENTS", frozenset({"testclient"}))
        patch.setattr(auth, "SCRYPT", auth.Scrypt(n=2**4, r=8, p=1))
        yield


@pytest.fixture(autouse=True, scope="session")
def _no_ocr_of_this_computer():
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(ocr.ENV, "off")
        yield


@pytest.fixture(autouse=True, scope="session")
def _store_mode():
    """Session-wide, so the browser test's server (a module fixture) gets it too."""
    try:
        if STORE_MODE == "local":
            yield
            return
        with pytest.MonkeyPatch.context() as patch:
            if STORE_MODE == "memory":
                patch.setattr(api, "Store", _memory_store)
            else:
                stack = hosted_stack_or_none()
                patch.setattr(api, "Store", lambda _data_dir: stack.store())
            yield
    finally:
        if _STACK:
            _STACK.pop().cleanup()
