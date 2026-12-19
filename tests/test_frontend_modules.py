"""M17b: the page's code as native ES modules. ``node --check`` reads one file at a time, so a name
used but not imported, or imported but not exported, would be found only by the person who opens
that tab: these read the modules together. The page itself is tested in test_e2e.py."""

import posixpath
import re
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from buildmetric.app import create_app
from tests.frontend import STATIC, scripts

IMPORT = re.compile(r'^import \{([^}]*)\} from "([^"]*)";$', re.M)
DECLARED = re.compile(r"^(export )?(?:async )?(?:function|const|let) (\w+)", re.M)


def _imports(text: str, path: str) -> dict[str, list[str]]:
    """The names a module imports, by the path of the module they come from."""
    found: dict[str, list[str]] = {}
    for names, source in IMPORT.findall(text):
        assert source.startswith("./"), (path, source)  # ours only: never another site's
        target = posixpath.normpath(posixpath.join(posixpath.dirname(path), source))
        assert target not in found, (path, target)
        found[target] = [name.strip() for name in names.split(",") if name.strip()]
    return found


def _code(text: str) -> str:
    """The module's own names and signs: without its imports, comments, quoted text, the words of
    its templates (what is in their ``${}`` stays) and its regular expressions."""
    text = IMPORT.sub("", text)
    out: list[str] = []
    braces: list[int] = []  # the templates open, each with the braces open in its ${}
    at = 0

    def template(at: int) -> int:
        """Past a template's words, to its end or into its next ``${``."""
        while text[at] != "`":
            if text.startswith("${", at):
                braces.append(0)
                out.append("(")
                return at + 2
            at += 2 if text[at] == "\\" else 1
        return at + 1

    while at < len(text):
        char = text[at]
        if text.startswith("//", at):
            at = (text + "\n").index("\n", at)
        elif text.startswith("/*", at):
            at = text.index("*/", at) + 2
        elif char == "`":
            at = template(at + 1)
        elif char == "}" and braces and braces[-1] == 0:
            braces.pop()
            out.append(")")
            at = template(at + 1)
        elif quoted := re.compile(r'"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'').match(text, at):
            out.append('""')
            at = quoted.end()
        elif char == "/" and re.search(r"(?:[(,=:\[!&|?{};+]|=>|\breturn)\s*$", "".join(out[-8:])):
            at = (
                re.compile(r"/(?:[^/\\\n\[]|\\.|\[(?:[^\]\\\n]|\\.)*\])+/[a-z]*")
                .match(text, at)
                .end()
            )
            out.append('""')
        else:
            if braces:
                braces[-1] += {"{": 1, "}": -1}.get(char, 0)
            out.append(char)
            at += 1
    assert not braces
    return "".join(out)


def _used(name: str, code: str) -> bool:
    """Used as a name: not a part (``x.name``) nor an object's key (``name: …``)."""
    return re.search(rf"(?:(?<![\w$.])|(?<=\.\.\.)){name}(?![\w$]|:)", code) is not None


def _called(name: str, code: str) -> bool:
    return re.search(rf"(?:(?<![\w$.])|(?<=\.\.\.)){name}(?:\(|\[|\??\.\w)", code) is not None


def _local(name: str, code: str) -> bool:
    """Declared inside the module too: a variable, a parameter or a part taken out of an object."""
    return (
        re.search(
            rf"\b(?:const|let|function) {name}\b"
            rf"|\b(?:const|let) [\[{{][^=;\n]*\b{name}\b[^=;\n]*[\]}}] (?:=|of)"
            rf"|\((?:[^()\n]*, )?{name}(?:, [^()\n]*| = [^()\n]*)?\) (?:=>|{{)|\b{name} =>",
            code,
        )
        is not None
    )


def test_the_page_loads_the_entry_module_and_no_other_script():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert re.findall(r"<script.*?</script>", html, re.S) == [
        '<script type="module" src="app.js"></script>'
    ]
    assert re.search(r"\son\w+=", html) is None  # no inline handler: script-src 'self'


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_node_check_reads_the_scripts_as_modules(tmp_path):
    """Without app/package.json, ``node --check`` finds no error in any ES module named .js: it
    takes the file for an old script, sees ``export`` and passes it unread."""
    config = STATIC.parent / "package.json"  # beside static/, so not served

    def passes(path) -> bool:
        return subprocess.run(["node", "--check", path], capture_output=True).returncode == 0

    broken = tmp_path / "static" / "broken.js"
    broken.parent.mkdir()
    broken.write_text("export function f() {\n  return (1;\n}\n", encoding="utf-8")
    shutil.copy(config, tmp_path / "package.json")
    assert not passes(broken)
    assert [path for path in scripts() if not passes(STATIC / path)] == []


def test_every_import_names_an_export_and_every_module_is_loaded():
    files = scripts()
    exported = {
        path: {name for export, name in DECLARED.findall(text) if export}
        for path, text in files.items()
    }
    imported: dict[str, set[str]] = {path: set() for path in files}
    graph = {}
    for path, text in files.items():
        assert len(re.findall(r"^import\b", text, re.M)) == len(IMPORT.findall(text)), path
        assert re.search(r"\bimport\(", text) is None, path  # none loaded later
        graph[path] = _imports(text, path)
        for target, names in graph[path].items():
            assert target in files, (path, target)
            assert set(names) <= exported[target], (path, target, set(names) - exported[target])
            assert len(names) == len(set(names)), (path, target)
            imported[target] |= set(names)
    # Each module is reached from the entry, and an export nobody imports is not left behind.
    reached, waiting = {"app.js"}, ["app.js"]
    while waiting:
        for target in graph[waiting.pop()]:
            if target not in reached:
                reached.add(target)
                waiting.append(target)
    assert reached == set(files)
    assert {p: exported[p] - imported[p] for p in files if exported[p] - imported[p]} == {}


def test_every_name_of_another_module_is_imported_where_it_is_used():
    files = scripts()
    top: dict[str, str] = {}
    for path, text in files.items():
        for _, name in DECLARED.findall(text):
            assert name not in top, (name, path, top[name])  # one name, one thing, as ever
            top[name] = path
    assert len(top) > 250
    missing, unused = [], []
    for path, text in files.items():
        code = _code(text)
        have = {name for names in _imports(text, path).values() for name in names}
        unused += [(path, name) for name in have if not _used(name, code)]
        for name, home in top.items():
            if home != path and name not in have and _used(name, code) and not _local(name, code):
                missing.append((path, name, home))
    assert missing == []
    assert unused == []


def test_a_module_runs_nothing_when_it_is_loaded():
    """Modules import one another both ways: safe only while loading one runs no code of another.
    What runs (the listeners, the first page) is in the entry."""
    for path, text in scripts().items():
        if path == "app.js":
            continue
        starts = {
            re.match(r"(?:export )?(?:async )?([a-z]+\b|\S+)", line).group(1)
            for line in text.splitlines()
            if line and not line[0].isspace()
        }
        allowed = {"import", "function", "const", "let", "//", "/**", "}", "};", "];", ");", "});"}
        assert starts <= allowed, (path, starts - allowed)
        # A constant is plain data or a function: it calls nothing imported.
        have = {name for names in _imports(text, path).values() for name in names}
        for value in re.findall(r"^(?:export )?(?:const|let) \w+ = (.*)$", text, re.M):
            if "=>" not in value:
                assert not any(_called(name, _code(value)) for name in have), (path, value)


@pytest.mark.parametrize("path", sorted(scripts()))
def test_every_module_is_served_as_a_script_of_this_site(path, tmp_path):
    response = TestClient(create_app(tmp_path / "data")).get(f"/{path}")
    assert response.status_code == 200
    # A browser refuses a module of another type; nosniff keeps it from guessing.
    assert response.headers["content-type"].split(";")[0] in {
        "text/javascript",
        "application/javascript",
    }
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-cache"  # asked again after an upgrade
    assert "script-src 'self'" in response.headers["content-security-policy"]
