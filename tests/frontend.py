"""The page's JavaScript as the tests read it: the entry ``app.js`` and every module it loads.

A check that looks for something in the frontend reads all of it through ``app_js()``, so that code
moved from one module to another stays checked."""

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "src" / "buildmetric" / "app" / "static"


def scripts() -> dict[str, str]:
    """Every JavaScript file served, by its path under the static folder."""
    found = {
        path.relative_to(STATIC).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(STATIC.rglob("*.js"))
    }
    # A check that reads nothing, or the entry alone, would pass without looking.
    assert "app.js" in found and len(found) > 30, sorted(found)
    return found


def app_js() -> str:
    """All of it, one module after another."""
    return "\n".join(scripts().values())


def constant(name: str, pattern: str) -> str:
    """What a top-level constant is set to: the part of ``pattern`` in its group, found once."""
    found = re.findall(rf"^(?:export )?const {name} = {pattern};", app_js(), re.S | re.M)
    assert len(found) == 1, (name, len(found))
    return found[0]
