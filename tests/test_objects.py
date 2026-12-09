"""The object stores the app keeps its files in (M10c): one contract, every store."""

import sys

import pytest

from buildmetric.app import objects as objects_module
from buildmetric.app.objects import LocalObjects, MemoryObjects, check_key


@pytest.fixture(params=["local", "memory"])
def objects(request, tmp_path):
    return LocalObjects(tmp_path / "data") if request.param == "local" else MemoryObjects()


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
    objects.append("p/audit.jsonl", b'{"n": 1}\n')
    objects.append("p/audit.jsonl", b'{"n": 2}\n')
    assert objects.get("p/audit.jsonl") == b'{"n": 1}\n{"n": 2}\n'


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
