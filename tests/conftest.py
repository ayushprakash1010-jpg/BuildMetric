"""BUILDMETRIC_TEST_STORE=memory runs every app the tests create on memory object stores (M10c).

    BUILDMETRIC_TEST_STORE=memory uv run pytest tests/test_app.py ...

The documents and the files go to two separate memory stores, so a route that reaches into the
data folder behind the store, or a key kept in the wrong store, fails. The AI settings
(``settings.json``) stay a file in the data folder in either mode, as in the app.

Sign-in (M10e): Starlette's TestClient calls itself "testserver" (Host) and "testclient" (its
address). The tests add both to the names taken as this computer, as Django's test runner adds
"testserver" to ALLOWED_HOSTS; ``tests/test_auth.py`` checks the app's own names without them.
Passwords are hashed with a cheap scrypt setting, so that signing in takes milliseconds.
"""

import os

import pytest

from buildmetric.app import api, auth
from buildmetric.app.objects import MemoryObjects
from buildmetric.app.store import Store

STORE_MODE = os.environ.get("BUILDMETRIC_TEST_STORE", "local")
if STORE_MODE not in ("local", "memory"):
    raise pytest.UsageError(f"BUILDMETRIC_TEST_STORE must be local or memory, not {STORE_MODE}")


def _memory_store(_data_dir: object) -> Store:
    return Store(docs=MemoryObjects(), blobs=MemoryObjects())


@pytest.fixture(autouse=True, scope="session")
def _test_client_names():
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(auth, "LOCAL_HOSTS", auth.LOCAL_HOSTS | {"testserver"})
        patch.setattr(auth, "LOCAL_CLIENTS", frozenset({"testclient"}))
        patch.setattr(auth, "SCRYPT", auth.Scrypt(n=2**4, r=8, p=1))
        yield


@pytest.fixture(autouse=True, scope="session")
def _store_mode():
    """Session-wide, so the browser test's server (a module fixture) gets it too."""
    if STORE_MODE != "memory":
        yield
        return
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(api, "Store", _memory_store)
        yield
