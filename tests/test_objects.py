"""The object stores the app keeps its files in (M10c): one contract, every store."""

import sys
import threading
from pathlib import Path

import pytest

from buildmetric.app import objects as objects_module
from buildmetric.app.objects import KeyRuleError, LocalObjects, MemoryObjects, check_key


@pytest.fixture(params=["local", "memory", "postgres", "postgres-one-role", "s3"])
def objects(request, tmp_path):
    """Every store, each new and empty. The hosted ones (M10d) when the hosted test stack is
    there (``tests/hosted_env.py``): PostgreSQL with the app's own role (two roles) and with a
    single role, and the S3 server."""
    if request.param == "local":
        return LocalObjects(tmp_path / "data")
    if request.param == "memory":
        return MemoryObjects()
    stack = request.getfixturevalue("hosted_stack")
    if request.param == "s3":
        return stack.s3()
    return stack.postgres(one_role=request.param == "postgres-one-role")


def test_put_get_exists_and_delete(objects):
    assert objects.get("a/b.txt") is None
    assert not objects.exists("a/b.txt")
    objects.put("a/b.txt", b"one")
    assert (objects.get("a/b.txt"), objects.exists("a/b.txt")) == (b"one", True)
    objects.put("a/b.txt", b"two")
    assert objects.get("a/b.txt") == b"two"
    objects.delete("a/b.txt")
    assert objects.get("a/b.txt") is None
    objects.delete("a/b.txt")  # nothing to delete: nothing happens


def test_create_never_writes_over(objects):
    assert objects.create("x/y.json", b"first") is True
    assert objects.create("x/y.json", b"second") is False
    assert objects.get("x/y.json") == b"first"


def test_append_adds_at_the_end(objects):
    objects.append("projects/p1/audit.jsonl", b'{"n": 1}\n')
    objects.append("projects/p1/audit.jsonl", b'{"n": 2}\n')
    assert objects.get("projects/p1/audit.jsonl") == b'{"n": 1}\n{"n": 2}\n'


@pytest.mark.parametrize(
    "key", ["projects/p1/audit.jsonl", "estimates/e1/audit.jsonl", "auth/audit.jsonl"]
)
def test_an_audit_log_only_grows(objects, key):
    objects.append(key, b"one\n")
    objects.put("projects/p1/x.jsonl", b"x")
    for refused in (
        lambda: objects.put(key, b"rewritten\n"),
        lambda: objects.create(key, b"new\n"),
        lambda: objects.delete(key),
        lambda: objects.move(key, "projects/p1/moved.jsonl"),
        lambda: objects.move("projects/p1/x.jsonl", key),
    ):
        with pytest.raises(KeyRuleError):
            refused()
    objects.append(key, b"two\n")
    assert objects.get(key) == b"one\ntwo\n"
    assert objects.get("projects/p1/x.jsonl") == b"x"
    # Only audit logs are appended to: every other key is written whole.
    with pytest.raises(KeyRuleError):
        objects.append("projects/p1/model.yaml", b"x")
    assert objects.get("projects/p1/model.yaml") is None


def test_a_baseline_is_written_once(objects):
    key = "projects/p1/baselines/20261209T101010-tender.json"
    assert objects.create(key, b"frozen") is True
    assert objects.create(key, b"again") is False
    objects.put("projects/p1/other.json", b"x")
    for refused in (
        lambda: objects.put(key, b"changed"),
        lambda: objects.delete(key),
        lambda: objects.move(key, "projects/p1/old.json"),
        lambda: objects.move("projects/p1/other.json", key),
        lambda: objects.append(key, b"more"),
    ):
        with pytest.raises(KeyRuleError):
            refused()
    assert objects.get(key) == b"frozen"
    assert objects.get("projects/p1/other.json") == b"x"
    # An estimate's baselines too.
    assert objects.create("estimates/e1/baselines/b.json", b"e") is True
    with pytest.raises(KeyRuleError):
        objects.put("estimates/e1/baselines/b.json", b"f")


def test_a_prefix_holding_an_audit_log_or_a_baseline_is_never_deleted(objects):
    objects.put("projects/p1/model.yaml", b"m")
    objects.append("projects/p1/audit.jsonl", b"line\n")
    objects.put("projects/p2/model.yaml", b"m")
    assert objects.create("projects/p2/baselines/b.json", b"b") is True
    for prefix in ("projects/p1", "projects", "projects/p2"):
        with pytest.raises(KeyRuleError):
            objects.delete_prefix(prefix)
    # Nothing at all was deleted.
    assert objects.get("projects/p1/model.yaml") == b"m"
    assert objects.get("projects/p2/model.yaml") == b"m"
    objects.put("projects/p1/drawings/revisions/d1/r1.pdf", b"r")
    objects.delete_prefix("projects/p1/drawings")
    assert objects.files("projects/p1/drawings/revisions/d1") == []


def test_racing_creates_have_one_winner(objects):
    key = "projects/p1/baselines/20261209T101010-race.json"
    won: list[int] = []

    def create(n: int) -> None:
        if objects.create(key, f"writer {n}".encode()):
            won.append(n)

    _together(create, range(16))
    assert len(won) == 1
    assert objects.get(key) == f"writer {won[0]}".encode()


def test_racing_appends_lose_no_line(objects):
    key = "projects/p1/audit.jsonl"

    def append(n: int) -> None:
        for i in range(8):
            objects.append(key, f"{n}-{i}\n".encode())

    _together(append, range(12))
    lines = objects.get(key).decode().splitlines()
    assert sorted(lines) == sorted(f"{n}-{i}" for n in range(12) for i in range(8))
    for n in range(12):  # each writer's lines in the order it wrote them
        assert [ln for ln in lines if ln.startswith(f"{n}-")] == [f"{n}-{i}" for i in range(8)]


def _together(work, args) -> None:
    """Runs ``work(arg)`` for every arg in threads that start at the same moment."""
    args = list(args)
    gate = threading.Barrier(len(args))
    errors: list[BaseException] = []

    def run(arg) -> None:
        try:
            gate.wait()
            work(arg)
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(a,)) for a in args]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []


def test_a_read_during_a_save_waits_for_it(tmp_path, monkeypatch):
    """On Windows a file is refused to a reader for the moment another thread replaces it: that
    was a 500 for a page that asked while the project was being saved."""
    local = LocalObjects(tmp_path / "data")
    local.put("projects/p1/meta.json", b"{}")
    read, refused = Path.read_bytes, []

    def busy(path):
        if len(refused) < 3:
            refused.append(path)
            raise PermissionError(13, "Permission denied", str(path))
        return read(path)

    monkeypatch.setattr(Path, "read_bytes", busy)
    assert local.get("projects/p1/meta.json") == b"{}"
    assert len(refused) == 3

    def never(path):
        raise PermissionError(13, "Permission denied", str(path))

    # A file this account may not read at all is still an error, never "there is none".
    monkeypatch.setattr(Path, "read_bytes", never)
    monkeypatch.setattr("buildmetric.app.objects.time.sleep", lambda seconds: None)
    with pytest.raises(PermissionError):
        local.get("projects/p1/meta.json")


def test_files_and_folders_list_one_level(objects):
    for key in ("p/b.txt", "p/a.txt", "p/sub/c.txt", "p/sub/deeper/d.txt", "q/e.txt"):
        objects.put(key, key.encode())
    files = objects.files("p")
    assert [f.name for f in files] == ["a.txt", "b.txt"]
    assert [f.size for f in files] == [7, 7]  # len(b"p/a.txt")
    assert all(f.modified > 0 for f in files)
    assert objects.folders("p") == ["sub"]
    assert [f.name for f in objects.files("p/sub")] == ["c.txt"]
    assert objects.folders("p/sub") == ["deeper"]
    assert (objects.files("none"), objects.folders("none")) == ([], [])


def test_delete_prefix_and_move(objects):
    for key in ("r/x/1.pdf", "r/x/2.pdf", "r/y/3.pdf"):
        objects.put(key, key.encode())
    objects.delete_prefix("r/x")
    assert objects.files("r/x") == []
    assert objects.get("r/y/3.pdf") == b"r/y/3.pdf"
    objects.put("r/z/4.pdf", b"old")
    objects.move("r/y/3.pdf", "r/z/4.pdf")  # replaces what was there
    assert (objects.get("r/y/3.pdf"), objects.get("r/z/4.pdf")) == (None, b"r/y/3.pdf")


def test_local_file_has_the_bytes_and_the_name(objects):
    objects.put("d/plan.pdf", b"%PDF-1.7 synthetic")
    with objects.local_file("d/plan.pdf") as path:
        assert path.name == "plan.pdf"
        assert path.read_bytes() == b"%PDF-1.7 synthetic"
    with pytest.raises(FileNotFoundError), objects.local_file("d/none.pdf"):
        pass


def test_keys_cannot_leave_the_store(objects):
    bad = ["", "/abs", "a//b", "../x", "a/../b", "a/./b", ".hidden", "a\\b", "C:/x", "a/b/", "a b"]
    for key in bad:
        with pytest.raises(ValueError):
            check_key(key)
        with pytest.raises(ValueError):
            objects.put(key, b"x")
        with pytest.raises(ValueError):
            objects.get(key)


def test_local_objects_are_the_files_of_the_data_folder(tmp_path):
    local = LocalObjects(tmp_path / "data")
    local.put("projects/p1/meta.json", b"{}")
    assert (tmp_path / "data" / "projects" / "p1" / "meta.json").read_bytes() == b"{}"
    # A write in progress (a hidden temporary file) is never listed as an object.
    (tmp_path / "data" / "projects" / "p1" / ".meta.json.abc123").write_bytes(b"half")
    assert [f.name for f in local.files("projects/p1")] == ["meta.json"]
    # The data folder's own file, not a copy.
    with local.local_file("projects/p1/meta.json") as path:
        assert path == tmp_path / "data" / "projects" / "p1" / "meta.json"


def test_a_failed_local_write_keeps_the_old_file(tmp_path, monkeypatch):
    local = LocalObjects(tmp_path / "data")
    local.put("projects/p1/model.yaml", b"old")

    def crash(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(objects_module.os, "replace", crash)
    with pytest.raises(OSError):
        local.put("projects/p1/model.yaml", b"new")
    monkeypatch.undo()
    assert local.get("projects/p1/model.yaml") == b"old"
    assert sorted(p.name for p in (tmp_path / "data" / "projects" / "p1").iterdir()) == [
        "model.yaml"
    ]


def test_memory_local_file_is_removed_after_the_block():
    memory = MemoryObjects()
    memory.put("d/plan.pdf", b"%PDF")
    with memory.local_file("d/plan.pdf") as path:
        kept = path
    assert not kept.exists() and not kept.parent.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to remove an open file")
def test_memory_local_file_left_open_fails_loudly():
    """A reader that leaves the temporary copy open is caught: the block cannot remove it."""
    import shutil

    memory = MemoryObjects()
    memory.put("d/plan.pdf", b"%PDF")
    handle = None
    with pytest.raises(PermissionError), memory.local_file("d/plan.pdf") as path:
        handle = path.open("rb")
        folder = path.parent
    handle.close()
    shutil.rmtree(folder, ignore_errors=True)
