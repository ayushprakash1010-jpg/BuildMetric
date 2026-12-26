"""Synthetic demonstration data packaged with BuildMetric (it works in a wheel and a container,
without the repository's ``examples/`` folder). Every value is invented.

- ``sample_project.yaml``: what completes the sample project once its floor plan
  (``plan.sample_plan_pdf``) is applied to its level: the level's heights, the rooms' finishes by
  room name, and the BOQ items.
- ``sample_hostel.yaml``, ``sample_annexe.yaml``, ``sample_frame.yaml`` and
  ``sample_estimate_priced.yaml``: copies of the repository's examples of the same names (a test
  keeps them alike), the blocks and the priced estimate of the sample estimate.

Nothing here measures anything: the takeoff engine measures the samples as any project.
"""

from __future__ import annotations

from importlib import resources
from typing import Any

from buildmetric import yamlio

PACKAGE = "buildmetric.samples"
#: The sample files, by name.
FILES = (
    "sample_project.yaml",
    "sample_hostel.yaml",
    "sample_annexe.yaml",
    "sample_frame.yaml",
    "sample_estimate_priced.yaml",
)


def sample_bytes(name: str) -> bytes:
    if name not in FILES:
        raise ValueError(f"not a sample file: {name}")
    return resources.files(PACKAGE).joinpath(name).read_bytes()


def sample_data(name: str) -> dict[str, Any]:
    raw = yamlio.load(sample_bytes(name))
    if not isinstance(raw, dict):  # pragma: no cover - the files are packaged
        raise ValueError(f"{name}: expected a YAML mapping")
    return raw
