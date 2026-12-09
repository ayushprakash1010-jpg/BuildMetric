"""Where the app keeps its files: a store of named objects (M10c).

A key is a path of names joined by "/", such as ``projects/<pid>/model.yaml``; a name starts
with a letter, a digit or "_" (never "." or ".."), so a key can never leave the store.

``LocalObjects`` keeps each object as the file ``<root>/<key>``: the data folder exactly as it
always was. ``MemoryObjects`` keeps them in memory, for tests: a route that reached into the data
folder behind the store fails there. A database or bucket store (M10d) implements the same
methods and passes the same tests (``tests/test_objects.py``).
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,120}")


def check_key(key: str) -> str:
    """The key itself, or ValueError when it is not a safe key."""
    if not isinstance(key, str) or not key or not all(_NAME.fullmatch(n) for n in key.split("/")):
        raise ValueError(f"not a valid object key: {key!r}")
    return key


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
        """Adds bytes at the end (an audit line), creating the object when there is none."""
        ...

    def delete(self, key: str) -> None:
        """Removes the object; nothing happens when there is none."""
        ...

    def delete_prefix(self, prefix: str) -> None:
        """Removes every object under ``prefix/``."""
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


class LocalObjects:
    """Each object is the file ``<root>/<key>``."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        return self.root.joinpath(*check_key(key).split("/"))

    def get(self, key: str) -> bytes | None:
        path = self._path(key)
        return path.read_bytes() if path.is_file() else None

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(path, data)

    def create(self, key: str, data: bytes) -> bool:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("xb") as handle:
                handle.write(data)
        except FileExistsError:
            return False
        return True

    def append(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("ab") as handle:
            handle.write(data)

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def delete_prefix(self, prefix: str) -> None:
        shutil.rmtree(self._path(prefix), ignore_errors=True)

    def move(self, src: str, dst: str) -> None:
        target = self._path(dst)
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
            self._data[check_key(key)] = (bytes(data), time.time())

    def create(self, key: str, data: bytes) -> bool:
        with self._lock:
            if check_key(key) in self._data:
                return False
            self._data[key] = (bytes(data), time.time())
            return True

    def append(self, key: str, data: bytes) -> None:
        with self._lock:
            old = self._data.get(check_key(key), (b"", 0.0))[0]
            self._data[key] = (old + bytes(data), time.time())

    def delete(self, key: str) -> None:
        with self._lock:
            self._data.pop(check_key(key), None)

    def delete_prefix(self, prefix: str) -> None:
        start = check_key(prefix) + "/"
        with self._lock:
            for key in [k for k in self._data if k.startswith(start)]:
                del self._data[key]

    def move(self, src: str, dst: str) -> None:
        with self._lock:
            entry = self._data.pop(check_key(src))
            self._data[check_key(dst)] = entry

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

    @contextmanager
    def local_file(self, key: str) -> Iterator[Path]:
        data = self.get(key)
        if data is None:
            raise FileNotFoundError(key)
        with tempfile.TemporaryDirectory(prefix="buildmetric-") as folder:
            path = Path(folder) / key.rsplit("/", 1)[-1]
            path.write_bytes(data)
            yield path


def write_atomic(path: Path, data: bytes) -> None:
    """Writes a file whole, so a crash never leaves a half-written model."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
