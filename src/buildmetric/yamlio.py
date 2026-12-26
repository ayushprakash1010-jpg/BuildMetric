"""YAML as BuildMetric reads and writes it: always with PyYAML's safe loader and dumper, in C
(libyaml, part of PyYAML's wheels) where this computer has it, else in Python. Both read and write
the same data; the one in C is several times faster, which a person feels at each edit of a large
model.

One thing is read otherwise than YAML has it: an item number is the text of the file. YAML takes
``code: 9.10`` without quotes for the number 9.1, which is another item, and 010 for 8."""

from __future__ import annotations

import copy
from functools import lru_cache
from typing import Any

import yaml

READER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
WRITER = getattr(yaml, "CSafeDumper", yaml.SafeDumper)


#: The fields that hold an item number, in a model and in an estimate; and the one whose keys are
#: item numbers (what a running bill has of each item).
_ITEM_NUMBERS = frozenset({"code", "same_as", "from_item"})
_BY_ITEM_NUMBER = frozenset({"quantities"})
_TEXT, _NOTHING = "tag:yaml.org,2002:str", "tag:yaml.org,2002:null"


class _Reader(READER):
    def construct_mapping(self, node: yaml.Node, deep: bool = False) -> dict[Any, Any]:
        if isinstance(node, yaml.MappingNode):
            for key, value in node.value:
                if not isinstance(key, yaml.ScalarNode):
                    continue  # refused below, as YAML that is no model
                if key.value in _ITEM_NUMBERS:
                    _as_written(value)
                elif key.value in _BY_ITEM_NUMBER and isinstance(value, yaml.MappingNode):
                    for number, _ in value.value:
                        _as_written(number)
        return super().construct_mapping(node, deep)


def _as_written(node: yaml.Node) -> None:
    if isinstance(node, yaml.ScalarNode) and node.tag != _NOTHING:
        node.tag = _TEXT


def load(source: bytes | str) -> Any:
    """What ``source`` says, as plain data. Raises ``yaml.YAMLError`` where it is not YAML."""
    return yaml.load(source, Loader=_Reader)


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
