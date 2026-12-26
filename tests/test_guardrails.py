"""Mechanical checks of the engineering rules in CLAUDE.md."""

import ast
import re
from pathlib import Path

from fastapi.routing import APIRoute

import buildmetric
from buildmetric.app import create_app, routes

PACKAGE = Path(buildmetric.__file__).parent


def _modules(*subpackages: str) -> list[Path]:
    roots = [PACKAGE / name for name in subpackages] or [PACKAGE]
    return sorted(path for root in roots for path in root.rglob("*.py"))


def _imported_modules(path: Path) -> list[str]:
    names: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
        elif isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
    return names


def test_takeoff_and_excel_never_import_ai_code():
    for path in _modules("takeoff", "excel"):
        for name in _imported_modules(path):
            assert not (name == "buildmetric.ai" or name.startswith("buildmetric.ai.")), path


def test_takeoff_and_excel_never_import_the_app():
    # The app applies human reviews to takeoff results (app/review.py), never the reverse: an
    # estimate's blocks are reviewed in the app, then combined by the engine.
    for path in _modules("takeoff", "excel"):
        for name in _imported_modules(path):
            assert not (name == "buildmetric.app" or name.startswith("buildmetric.app.")), path


def test_excel_and_cli_do_no_quantity_arithmetic():
    for path in [*_modules("excel"), PACKAGE / "cli.py"]:
        assert "buildmetric.units" not in _imported_modules(path), path


#: Applies stored human verifications (fingerprint match) to takeoff lines; nothing else may.
HUMAN_REVIEW = PACKAGE / "app" / "review.py"


def test_no_code_sets_a_verified_status():
    def is_verified(node: ast.AST | None) -> bool:
        if isinstance(node, ast.Attribute) and node.attr == "VERIFIED":
            return True
        # Status("VERIFIED") would be the same thing spelt differently.
        return isinstance(node, ast.Call) and any(
            isinstance(a, ast.Constant) and a.value == "VERIFIED" for a in node.args
        )

    for path in _modules():
        if path == HUMAN_REVIEW:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.keyword) and node.arg == "status":
                assert not is_verified(node.value), f"{path}:{node.value.lineno}"
            if isinstance(node, ast.Assign | ast.AnnAssign):
                assert not is_verified(node.value), f"{path}:{node.lineno}"


def test_verified_is_applied_only_from_a_recorded_decision():
    # In the review module, VERIFIED is assigned once, inside apply_review, guarded by a lookup
    # of the line's fingerprint in the stored human decisions.
    tree = ast.parse(HUMAN_REVIEW.read_text(encoding="utf-8"))
    assigns = [
        (fn.name, node)
        for fn in tree.body
        if isinstance(fn, ast.FunctionDef)
        for node in ast.walk(fn)
        if isinstance(node, ast.Assign)
        and isinstance(node.value, ast.Attribute)
        and node.value.attr == "VERIFIED"
    ]
    assert [name for name, _ in assigns] == ["apply_review"]
    source = ast.unparse(tree)
    assert "if mark in verified and line.status in VERIFIABLE" in source


#: The app's routes (M17): api.py puts the app together, each module of routes/ is an area of it.
#: A check on "the routes" reads them all, so none can hide in a module a check does not open.
ROUTES = PACKAGE / "app" / "routes"
ROUTE_MODULES = [PACKAGE / "app" / "api.py", *sorted(ROUTES.rglob("*.py"))]


def _routes_source() -> str:
    return "\n".join(path.read_text(encoding="utf-8") for path in ROUTE_MODULES)


def test_every_module_of_routes_is_read_here_and_registered(tmp_path):
    """The checks below read every route, and every area with routes is on the app."""
    areas = {path.stem for path in ROUTES.glob("*.py")} - {"__init__", "common", "context"}
    assert {area.__name__.rsplit(".", 1)[1] for area in routes.AREAS} == areas
    assert len(routes.AREAS) == len(areas) > 10
    declared = len(re.findall(r"@app\.(?:get|post|put|patch|delete)\(", _routes_source()))
    served = [r for r in create_app(tmp_path).routes if isinstance(r, APIRoute)]
    assert declared == len(served) > 100
    for path in _modules("app"):  # and no route is declared anywhere else
        if path not in ROUTE_MODULES:
            assert "@app." not in path.read_text(encoding="utf-8"), path


#: Where a rule set may be marked CONFIRMED: the RuleSet method, called only by the app's
#: confirm route with the engineer's name and date.
RULESET = PACKAGE / "rules" / "ruleset.py"
CONFIRM_ROUTE = ROUTES / "projects.py"


def test_rule_sets_are_confirmed_only_by_a_named_person():
    def confirms(node: ast.AST) -> bool:
        return isinstance(node, ast.Constant) and node.value == "CONFIRMED"

    for path in _modules():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            # {"status": "CONFIRMED"} or status="CONFIRMED" outside RuleSet.confirmed().
            if isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values, strict=True):
                    if isinstance(key, ast.Constant) and key.value == "status":
                        assert not confirms(value) or path == RULESET, f"{path}:{node.lineno}"
            if isinstance(node, ast.keyword) and node.arg == "status":
                assert not confirms(node.value), f"{path}:{node.value.lineno}"
        callers = [
            n
            for n in ast.walk(tree)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.func.attr == "confirmed"
        ]
        assert not callers or path == CONFIRM_ROUTE, path
    source = ast.unparse(ast.parse(CONFIRM_ROUTE.read_text(encoding="utf-8")))
    assert "rules.confirmed(body.confirmed_by, body.confirmed_on)" in source
    assert "if not body.checked:" in source


#: Modules that talk to a network. The drawing reader, local OCR included, imports none.
NETWORK = {"socket", "ssl", "http", "urllib", "requests", "httpx", "aiohttp", "ftplib", "smtplib"}


def test_drawings_stay_on_this_computer():
    """CLAUDE.md rule 2: reading a drawing sends nothing. The drawing reader and the geometry
    never import the AI helper, and nothing in them (local OCR of SHX text included) imports a
    network module. Only the AI's own readers send pictures, through the gateway, for a project
    whose owner allowed it."""
    for path in _modules("drawing", "geometry"):
        for name in _imported_modules(path):
            assert not (name == "buildmetric.ai" or name.startswith("buildmetric.ai.")), path
            assert name.split(".")[0] not in NETWORK and name != "google", (path, name)


def test_the_app_reaches_stored_files_only_through_the_store():
    """M10c: the routes take drawings and workbooks from the store as bytes (or as a file for a
    ``with`` block), never by a path into the data folder, so a database or bucket store (M10d)
    works the same. Only the local object store (``app/objects.py``) touches the data folder."""
    api = _routes_source()
    for banned in ("FileResponse", "drawing_path", "revision_path", "export_dir", "data_dir /"):
        assert banned not in api, banned
    # The routes use the store's methods, never its object stores directly; the one exception is
    # the accounts of sign-in (M10e, ``auth.py``), records kept in the documents store.
    assert api.count("store.docs") == api.count("Accounts(store.docs)") == 1
    assert "store.blobs" not in api
    store = (PACKAGE / "app" / "store.py").read_text(encoding="utf-8")
    for banned in ("open(", "read_bytes", "write_bytes", "shutil", "os.replace", "mkdir", "glob("):
        assert banned not in store, banned


def test_only_the_client_talks_to_the_ai_service():
    """Everything sent goes through one gateway (consent, the log) and one client (the pacing)."""
    network = {"urllib", "http", "socket", "ssl", "requests", "httpx"}
    for path in _modules("ai"):
        if path.name != "client.py":
            assert not {name.split(".")[0] for name in _imported_modules(path)} & network, path
    for path in _modules():
        text = path.read_text(encoding="utf-8")
        if "generativelanguage" in text:
            assert path == PACKAGE / "ai" / "client.py", path
        if "GeminiClient(" in text:
            assert path in (PACKAGE / "ai" / "client.py", ROUTES / "context.py"), path


def test_every_text_and_picture_passes_the_price_check():
    """A client is asked only by the gateway, which blanks the sums of money of every text it is
    given, and by the key's test on Settings, which sends nothing of a project. A reader that sends
    pictures first asks whether their page shows prices."""
    asks = set()
    for path in _modules():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "ask"
                and ast.unparse(node.func.value).split(".")[-1].strip("_()") == "client"
            ):
                asks.add(path)
    assert asks == {PACKAGE / "ai" / "gateway.py", ROUTES / "settings.py"}
    gateway = ast.parse((PACKAGE / "ai" / "gateway.py").read_text(encoding="utf-8"))
    ask = next(n for n in ast.walk(gateway) if isinstance(n, ast.FunctionDef) and n.name == "ask")
    lines = {
        ast.unparse(n.func): n.lineno
        for n in ast.walk(ask)
        if isinstance(n, ast.Call) and not isinstance(n.func, ast.Call)
    }
    assert lines["without_prices"] < lines["self._book.answer"] < lines["self._client.ask"]
    readers = PACKAGE / "ai" / "readers"
    for path in readers.glob("*.py"):
        names = {
            alias.name
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.ImportFrom)
            for alias in node.names
        }
        sends = {n for n in names if n.endswith(("_picture", "_pictures"))} or "tables" in names
        if sends and path.name != "tables.py":  # tables.py cuts out what those readers let it
            assert names & {"blocked", "priced"}, path.name


def test_the_ai_never_sees_rates_or_changes_the_model():
    """The readers take nothing of an estimate (its rates and amounts), and the background run
    writes only its own records: the model and the drawings change when a person accepts."""
    for path in _modules("ai"):
        names = set(_imported_modules(path))
        assert not any(n.startswith("buildmetric.model.estimate") for n in names), path
        assert not any(n.startswith("buildmetric.app") for n in names), path
        assert not any(n.startswith("buildmetric.takeoff") for n in names), path
    jobs = (PACKAGE / "app" / "jobs.py").read_text(encoding="utf-8")
    for write in ("save_model", "update_drawing", "add_drawing", "save_review", "accept("):
        assert write not in jobs, write


def test_the_checker_only_reads():
    """The pre-issue check (Phase 3) finds and reports: it reads the project and changes nothing
    of it. Setting a finding aside is a person's action, through its own route."""
    reads = {
        "ai_decisions",
        "ai_run",
        "baseline",
        "check_seen",
        "deleted_drawings",
        "evidence",
        "extraction",
        "list_baselines",
        "meta",
        "model",
        "model_bytes",
        "review",
        "ruleset",
    }
    for name in ("checker.py", "measure.py"):
        tree = ast.parse((PACKAGE / "app" / name).read_text(encoding="utf-8"))
        used = {
            node.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "store"
        }
        assert used <= reads, (name, used - reads)


def _store_calls(node: ast.AST) -> set[str]:
    """What a piece of code calls on a store (``store.x`` or ``self._store.x``)."""
    out = set()
    for n in ast.walk(node):
        if not isinstance(n, ast.Attribute):
            continue
        owner = n.value
        named = isinstance(owner, ast.Name) and owner.id == "store"
        if named or (isinstance(owner, ast.Attribute) and owner.attr == "_store"):
            out.add(n.attr)
    return out


def test_asking_the_copilot_only_reads():
    """The copilot (Phase 4) answers by reading the project; what it proposes changes nothing.
    Only ``apply_changes`` writes, called only from ``Copilot.decide`` (a person's click, through
    a route that needs ``project.edit``); the worker keeps only the conversation."""
    tree = ast.parse((PACKAGE / "app" / "copilot.py").read_text(encoding="utf-8"))
    top = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef | ast.FunctionDef)}
    reads = {"baseline", "places", "extraction", "list_baselines", "meta", "model", "ruleset"}
    assert _store_calls(top["StoreDesk"]) <= reads, _store_calls(top["StoreDesk"]) - reads
    methods = {n.name: n for n in top["Copilot"].body if isinstance(n, ast.FunctionDef)}
    kept = {"copilot_conversation", "copilot_conversations", "save_copilot_conversation"}
    for name in ("_work", "ask", "conversation", "conversations"):
        assert _store_calls(methods[name]) <= kept | {"audit"}, name
    callers = {
        name
        for name, node in {**{k: v for k, v in top.items() if k != "Copilot"}, **methods}.items()
        for n in ast.walk(node)
        if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "apply_changes"
    }
    assert callers == {"decide"}
    api = _routes_source()
    assert api.count("copilot.decide(") == 1
    assert '"/api/projects/{pid}/copilot/{cid}/decide", dependencies=[need("project.edit")]' in api
    # The AI side never reaches the store, the model's files or a drawing.
    ai_side = ast.parse((PACKAGE / "ai" / "copilot.py").read_text(encoding="utf-8"))
    assert _store_calls(ai_side) == set()


def test_the_consultant_memory_sends_nothing_and_writes_only_on_a_click():
    """The consultant memory (Phase 5) is code only: it asks no AI (it works with the AI helper
    off) and takes of the AI package only text helpers. What it proposes reads the project; the
    model and the drawings change only in ``accept`` (a person's click, through a route that needs
    ``project.edit``), a consultant's memory only in ``remember``, ``forget``, ``forget_project``
    and ``rename``."""
    path = PACKAGE / "app" / "memory.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    from_ai = {
        (node.module, alias.name)
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("buildmetric.ai")
        for alias in node.names
    }
    assert from_ai == {
        ("buildmetric.ai.gateway", "without_prices"),
        ("buildmetric.ai.readers", "notes"),
    }
    network = {"urllib", "http", "socket", "ssl", "requests", "httpx"}
    assert not {name.split(".")[0] for name in _imported_modules(path)} & network
    called = {
        getattr(n.func, "attr", getattr(n.func, "id", None))
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
    }
    assert not called & {"ask", "Gateway", "GeminiClient", "StoreBook", "start", "log_ai_request"}
    top = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    writes = {
        "save_model",
        "update_drawing",
        "add_memory_decisions",
        "save_consultant",
        "delete_consultant",
        "set_consultant",
        "save_extraction",
        "audit",
    }
    where = {name: _store_calls(node) & writes for name, node in top.items()}
    assert {name: found for name, found in where.items() if found} == {
        "remember": {"save_consultant", "set_consultant", "audit"},
        "forget": {"save_consultant"},
        "forget_project": {"save_consultant"},
        "rename": {"save_consultant"},
        "accept": {"save_model", "add_memory_decisions", "audit"},
        "reject": {"add_memory_decisions", "audit"},
        "_apply_layers": {"update_drawing", "audit"},
    }
    callers = {
        name
        for name, node in top.items()
        for n in ast.walk(node)
        if isinstance(n, ast.Call)
        and getattr(n.func, "id", None) in ("_apply_layers", "read_drawing")
    }
    assert callers == {"accept", "_apply_layers"}
    api = _routes_source()
    assert api.count("memory.accept(") == 1 and api.count("memory.remember(") == 1
    assert '"/api/projects/{pid}/memory/decide", dependencies=[need("project.edit")]' in api
    assert '"/api/projects/{pid}/memory/remember", dependencies=[need("project.edit")]' in api
    for route in ("", "/forget"):
        assert f'"/api/memory/{{mid}}{route}", dependencies=[need("settings")]' in api
