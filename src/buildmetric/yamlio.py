"""YAML as BuildMetric reads and writes it: always with PyYAML's safe loader and dumper, in C
(libyaml, part of PyYAML's wheels) where this computer has it, else in Python. Both read and write
the same data; the one in C is several times faster, which a person feels at each edit of a large
model."""

from __future__ import annotations

import copy
from functools import lru_cache
from typing import Any

import yaml

READER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
WRITER = getattr(yaml, "CSafeDumper", yaml.SafeDumper)


def load(source: bytes | str) -> Any:
    """What ``source`` says, as plain data. Raises ``yaml.YAMLError`` where it is not YAML."""
    return yaml.load(source, Loader=READER)


def dump(data: Any) -> str:
    """``data`` as YAML, in its own order, readable in an editor."""
    return yaml.dump(data, Dumper=WRITER, sort_keys=False, allow_unicode=True, width=100)


@lru_cache(maxsize=8)
def _parsed(source: bytes) -> Any:
    return load(source)


def load_stored(source: bytes) -> Any:
    """``load`` of a stored file that several steps of one request read, each on its own: parsed
    once for as long as its bytes are the same. Each caller gets a copy of their own."""
    return copy.deepcopy(_parsed(source))
