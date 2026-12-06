"""Loading building models from YAML."""

from __future__ import annotations

import hashlib
from pathlib import Path

import yaml

from buildmetric.model.building import ProjectModel


def load_model(path: str | Path) -> tuple[ProjectModel, str]:
    """Returns the validated model and the SHA-256 of the file (recorded in outputs)."""
    data = Path(path).read_bytes()
    raw = yaml.safe_load(data)
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: expected a YAML mapping at the top level")
    return ProjectModel.model_validate(raw), hashlib.sha256(data).hexdigest()
