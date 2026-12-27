"""The workflow of GitHub Actions (``.github/workflows/ci.yml``): the checks it runs, on the Python
the container runs, and what it may not do. It is not run here."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from buildmetric import yamlio

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / ".github" / "workflows"


@pytest.fixture(scope="module")
def text() -> str:
    return (FOLDER / "ci.yml").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def workflow(text):
    data = yamlio.load(text)
    data["on"] = data.pop(True)  # "on" is true to YAML 1.1
    return data


@pytest.fixture(scope="module")
def steps(workflow):
    return [step for job in workflow["jobs"].values() for step in job["steps"]]


def test_it_runs_on_the_python_and_the_uv_of_the_container(workflow, steps):
    """Written and tested on a newer Python alone, a version the container does not run."""
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    (python,) = set(re.findall(r"^FROM python:(\d+\.\d+)-", dockerfile, re.M))
    (uv,) = re.findall(r"astral-sh/uv:([\d.]+)", dockerfile)
    assert workflow["env"]["UV_PYTHON"] == python == "3.12"
    (setup,) = [s for s in steps if "setup-uv@" in s.get("uses", "")]
    assert setup["with"]["version"] == uv
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["requires-python"] == f">={python}"  # the oldest one is the one tested


def test_it_runs_every_check(steps):
    runs = "\n".join(step.get("run", "") for step in steps)
    for check in (
        "uv sync --locked",
        "node --check",
        "ruff check .",
        "ruff format --check .",
        "python -m buildmetric.licences --check",
        "playwright install --with-deps chromium",
        "pytest",
    ):
        assert check in runs, check
    assert "-exec" not in runs, "find gives 0 whatever a command of -exec says: use xargs"
    assert "|| true" not in runs
    assert not any(step.get("continue-on-error") for step in steps)
    # The browser tests are skipped where there is no browser: not there.
    (tests,) = [s for s in steps if "pytest" in s.get("run", "")]
    assert tests["env"]["BUILDMETRIC_TEST_BROWSER"] == "required"


def test_it_may_only_read_the_repository(workflow, steps, text):
    assert workflow["permissions"] == {"contents": "read"}
    assert set(workflow["on"]) == {"push", "pull_request", "workflow_dispatch"}
    assert workflow["on"]["push"] == {"branches": ["main"]}
    for job in workflow["jobs"].values():
        assert "permissions" not in job
        assert job["timeout-minutes"] <= 60
    (checkout,) = [s for s in steps if "actions/checkout@" in s.get("uses", "")]
    assert checkout["with"]["persist-credentials"] is False
    assert "secrets." not in text and "github.event" not in text
    assert "benchmarks" not in text and "upload-artifact" not in text


def test_every_action_is_one_commit_not_a_tag_that_can_move(text):
    used = re.findall(r"uses:\s*(\S+)(.*)", text)
    assert used
    for action, version in used:
        assert re.fullmatch(r"[\w-]+/[\w-]+@[0-9a-f]{40}", action), action
        assert re.fullmatch(r"\s+# v\d+\.\d+\.\d+", version), (action, version)
