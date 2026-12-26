"""Where the app keeps its files: a store of named objects (M10c).

A key is a path of names joined by "/", such as ``projects/<pid>/model.yaml``; a name starts
with a letter, a digit or "_" (never "." or ".."), so a key can never leave the store.

``LocalObjects`` keeps each object as the file ``<root>/<key>``: the data folder exactly as it
always was. ``MemoryObjects`` keeps them in memory, for tests: a route that reached into the data
folder behind the store fails there. The database and bucket stores (``hosted.py``, M10d)
implement the same methods and pass the same tests (``tests/test_objects.py``).

Two kinds of key have a rule of their own, the same in every store (M10d):

- an audit log (``APPEND_ONLY``) only grows: ``append`` is the one way to write it, and it is
  never written over, deleted or moved; ``append`` writes no other key;
- a baseline (``CREATE_ONLY``) is written once, by ``create``, and never changed or deleted.

A write the rule forbids raises ``KeyRuleError`` and changes nothing.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,120}")
#: Audit logs: of a project, of an estimate, of sign-in (``auth.py``). They only grow.
APPEND_ONLY = re.compile(r"(?:(?:projects|estimates)/[^/]+/|auth/)audit\.jsonl")
#: Baselines of a project or an estimate: written once, never changed.
CREATE_ONLY = re.compile(r"(?:projects|estimates)/[^/]+/baselines/[^/]+")


class KeyRuleError(ValueError):
    """A write its key's rule forbids: an audit log only grows, a baseline is written once."""


def check_key(key: str) -> str:
    """The key itself, or ValueError when it is not a safe key."""
    if not isinstance(key, str) or not key or not all(_NAME.fullmatch(n) for n in key.split("/")):
        raise ValueError(f"not a valid object key: {key!r}")
    return key


def is_protected(key: str) -> bool:
    """Whether the key is an audit log or a baseline (never deleted, moved or written over)."""
    return bool(APPEND_ONLY.fullmatch(key) or CREATE_ONLY.fullmatch(key))


def check_write(key: str, how: str) -> str:
    """The key, when ``how`` (put, create, append, delete, move) may write it; else KeyRuleError.
    Every store calls it before it changes anything."""
    check_key(key)
    if APPEND_ONLY.fullmatch(key):
        if how != "append":
            raise KeyRuleError(f"{key} is an audit log: it only grows ({how} refused)")
    elif how == "append":
        raise KeyRuleError(f"{key} is not an audit log: only audit logs are appended to")
    elif CREATE_ONLY.fullmatch(key) and how != "create":
        raise KeyRuleError(f"{key} is a baseline: it is written once ({how} refused)")
    return key


def check_prefix_delete(prefix: str, keys: list[str]) -> None:
    """KeyRuleError when any of ``keys`` (those under ``prefix``) may never be deleted."""
    kept = [k for k in keys if is_protected(k)]
    if kept:
        raise KeyRuleError(
            f"{prefix}/ holds {len(kept)} audit log(s) or baseline(s), which are never "
            f"deleted (first: {kept[0]}); nothing was deleted"
        )


@dataclass(frozen=True)
class ObjectInfo:
    name: str  # the last name of the key
    size: int  # bytes
    modified: float  # POSIX time of the last write


class ObjectStore(Protocol):
    def get(self, key: str) -> bytes | None:
        """The object's bytes, or None when there is none."""
        ...

    def exists(self, key: str) -> bool: ...

    def put(self, key: str, data: bytes) -> None:
        """Writes the object whole: a reader sees the old bytes or the new, never a mix."""
        ...

    def create(self, key: str, data: bytes) -> bool:
        """Writes a new object; False, and nothing written, when the key is taken."""
        ...

    def append(self, key: str, data: bytes) -> None:
        """Adds bytes at the end of an audit log, creating it when there is none."""
        ...

    def delete(self, key: str) -> None:
        """Removes the object; nothing happens when there is none."""
        ...

    def delete_prefix(self, prefix: str) -> None:
        """Removes every object under ``prefix/``; nothing at all when one of them is an audit
        log or a baseline (KeyRuleError)."""
        ...

    def move(self, src: str, dst: str) -> None:
        """Renames an object, replacing ``dst``."""
        ...

    def files(self, prefix: str) -> list[ObjectInfo]:
        """The objects directly under ``prefix/`` (not deeper), by name."""
        ...

    def folders(self, prefix: str) -> list[str]:
        """The names of the folders directly under ``prefix/`` that hold an object, by name."""
        ...

    def local_file(self, key: str) -> AbstractContextManager[Path]:
        """A file on this computer with the object's bytes, for code that reads a path (the
        drawing reader), for the length of a ``with`` block. FileNotFoundError when missing."""
        ...


_APPEND_LOCK = threading.Lock()


class LocalObjects:
    """Each object is the file ``<root>/<key>``."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        return self.root.joinpath(*check_key(key).split("/"))

    def get(self, key: str) -> bytes | None:
        path = self._path(key)
        if not path.is_file():
            return None
        try:
            return _patiently(path.read_bytes)
        except FileNotFoundError:  # deleted since
            return None

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def put(self, key: str, data: bytes) -> None:
        path = self._path(check_write(key, "put"))
        path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(path, data)

    def create(self, key: str, data: bytes) -> bool:
        path = self._path(check_write(key, "create"))
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("xb") as handle:
                handle.write(data)
        except FileExistsError:
            return False
        return True

    def append(self, key: str, data: bytes) -> None:
        path = self._path(check_write(key, "append"))
        path.parent.mkdir(parents=True, exist_ok=True)
        # On Windows "append" mode seeks to the end and then writes: two threads appending at
        # once could write over each other's line. One append at a time in this process.
        with _APPEND_LOCK, path.open("ab") as handle:
            handle.write(data)

    def delete(self, key: str) -> None:
        self._path(check_write(key, "delete")).unlink(missing_ok=True)

    def delete_prefix(self, prefix: str) -> None:
        folder = self._path(prefix)
        if not folder.is_dir():
            return
        keys = [
            f"{prefix}/{p.relative_to(folder).as_posix()}" for p in folder.rglob("*") if p.is_file()
        ]
        check_prefix_delete(prefix, keys)
        shutil.rmtree(folder, ignore_errors=True)

    def move(self, src: str, dst: str) -> None:
        check_write(src, "move")
        target = self._path(check_write(dst, "move"))
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(self._path(src), target)

    def files(self, prefix: str) -> list[ObjectInfo]:
        folder = self._path(prefix)
        if not folder.is_dir():
            return []
        out = []
        for path in sorted(folder.iterdir()):
            # Names a key cannot have (a write in progress, ".x.tmp") are not objects.
            if _NAME.fullmatch(path.name) and path.is_file():
                st = path.stat()
                out.append(ObjectInfo(path.name, st.st_size, st.st_mtime))
        return out

    def folders(self, prefix: str) -> list[str]:
        folder = self._path(prefix)
        if not folder.is_dir():
            return []
        return [p.name for p in sorted(folder.iterdir()) if _NAME.fullmatch(p.name) and p.is_dir()]

    @contextmanager
    def local_file(self, key: str) -> Iterator[Path]:
        path = self._path(key)
        if not path.is_file():
            raise FileNotFoundError(key)
        yield path

    def ready(self) -> bool:
        return self.root.is_dir()


class MemoryObjects:
    """Objects in memory, for tests. ``local_file`` writes a temporary copy and removes it
    after the block, strictly: a reader that left the file open fails there (on Windows an open
    file cannot be removed)."""

    def __init__(self) -> None:
        self._data: dict[str, tuple[bytes, float]] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> bytes | None:
        with self._lock:
            found = self._data.get(check_key(key))
        return found[0] if found else None

    def exists(self, key: str) -> bool:
        with self._lock:
            return check_key(key) in self._data

    def put(self, key: str, data: bytes) -> None:
        with self._lock:
            self._data[check_write(key, "put")] = (bytes(data), time.time())

    def create(self, key: str, data: bytes) -> bool:
        with self._lock:
            if check_write(key, "create") in self._data:
                return False
            self._data[key] = (bytes(data), time.time())
            return True

    def append(self, key: str, data: bytes) -> None:
        with self._lock:
            old = self._data.get(check_write(key, "append"), (b"", 0.0))[0]
            self._data[key] = (old + bytes(data), time.time())

    def delete(self, key: str) -> None:
        with self._lock:
            self._data.pop(check_write(key, "delete"), None)

    def delete_prefix(self, prefix: str) -> None:
        start = check_key(prefix) + "/"
        with self._lock:
            keys = [k for k in self._data if k.startswith(start)]
            check_prefix_delete(prefix, keys)
            for key in keys:
                del self._data[key]

    def move(self, src: str, dst: str) -> None:
        check_write(src, "move")
        check_write(dst, "move")
        with self._lock:
            entry = self._data.pop(src)
            self._data[dst] = entry

    def files(self, prefix: str) -> list[ObjectInfo]:
        start = check_key(prefix) + "/"
        with self._lock:
            found = [
                ObjectInfo(k[len(start) :], len(v[0]), v[1])
                for k, v in self._data.items()
                if k.startswith(start) and "/" not in k[len(start) :]
            ]
        return sorted(found, key=lambda info: info.name)

    def folders(self, prefix: str) -> list[str]:
        start = check_key(prefix) + "/"
        with self._lock:
            names = {
                k[len(start) :].split("/", 1)[0]
                for k in self._data
                if k.startswith(start) and "/" in k[len(start) :]
            }
        return sorted(names)

    def all_keys(self) -> list[str]:
        """Every key held, sorted (for tests)."""
        with self._lock:
            return sorted(self._data)

    def local_file(self, key: str) -> AbstractContextManager[Path]:
        data = self.get(key)
        if data is None:
            raise FileNotFoundError(key)
        return temporary_copy(key, data)

    def ready(self) -> bool:
        return True


def keys_under(objects: ObjectStore, prefix: str) -> list[str]:
    """Every key under ``prefix/``, at any depth, sorted (through ``files`` and ``folders``)."""
    out = [f"{prefix}/{info.name}" for info in objects.files(prefix)]
    for name in objects.folders(prefix):
        out += keys_under(objects, f"{prefix}/{name}")
    return sorted(out)


@contextmanager
def temporary_copy(key: str, data: bytes) -> Iterator[Path]:
    """The bytes of object ``key`` as a file of its name in a new temporary folder, removed after
    the ``with`` block (strictly: on Windows a file left open there fails the block)."""
    with tempfile.TemporaryDirectory(prefix="buildmetric-") as folder:
        path = Path(folder) / key.rsplit("/", 1)[-1]
        path.write_bytes(data)
        yield path


def _patiently[T](work: Callable[[], T]) -> T:
    """``work``, tried again for a moment (1 s): on Windows a file is refused to the thread that
    replaces it while another one (a request, the AI worker) has it open to read, and to the one
    that reads it while it is being replaced."""
    for _ in range(39):
        try:
            return work()
        except PermissionError:
            time.sleep(0.025)
    return work()


def write_atomic(path: Path, data: bytes) -> None:
    """Writes a file whole, so a crash never leaves a half-written model."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        _patiently(lambda: os.replace(tmp, path))
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
