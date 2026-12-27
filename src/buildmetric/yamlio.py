"""YAML as BuildMetric reads and writes it: always with PyYAML's safe loader and dumper, in C
(libyaml, part of PyYAML's wheels) where this computer has it, else in Python. Both read and write
the same data; the one in C is several times faster, which a person feels at each edit of a large
model.

Two things are read otherwise than YAML has them:

- an item number is the text of the file. YAML takes ``code: 9.10`` without quotes for the number
  9.1, which is another item, and 010 for 8;
- a file does not repeat a part of itself by an alias (``&name``, ``*name``): a few lines of them
  stand for millions of values. No file BuildMetric writes has one.

Whatever is wrong with a file is a ``yaml.YAMLError``, a date of month 13 too."""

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

#: A model nests about ten deep. What nests a hundred times deeper can be read, but not copied or
#: sent as JSON any more.
_DEEPEST = 100
#: A file stored before aliases were refused may have some (a file written by hand, uploaded): so
#: many times what it has written may it stand for, and no more.
_EXPANDS = 10


class NotRead(yaml.MarkedYAMLError, ValueError):
    """YAML that BuildMetric does not read, and where it is in the file."""

    def __init__(self, problem: str, node: yaml.Node) -> None:
        super().__init__(problem=problem, problem_mark=node.start_mark)


def _parts(node: yaml.Node) -> list[yaml.Node]:
    if isinstance(node, yaml.MappingNode):
        return [part for pair in node.value for part in pair]
    return node.value if isinstance(node, yaml.SequenceNode) else []


def _repeated(root: yaml.Node) -> yaml.Node | None:
    """A part of the file that an alias repeats: reached twice, from two places."""
    seen, todo = {id(root)}, [(root, 1)]
    while todo:
        node, depth = todo.pop()
        if depth > _DEEPEST:
            raise NotRead(f"this file nests more than {_DEEPEST} levels deep", node)
        for part in _parts(node):
            if id(part) in seen:
                return part
            seen.add(id(part))
            if part.value and not isinstance(part, yaml.ScalarNode):
                todo.append((part, depth + 1))
    return None


def _expands(root: yaml.Node) -> bool:
    """Whether a file with aliases stands for far more than it has written, or for itself."""
    sizes: dict[int, int] = {}
    within: set[int] = set()
    todo = [(root, False)]
    while todo:
        node, counted = todo.pop()
        if counted:
            within.discard(id(node))
            sizes[id(node)] = 1 + sum(sizes[id(part)] for part in _parts(node))
        elif id(node) in within:
            return True
        elif id(node) not in sizes:
            within.add(id(node))
            todo += [(node, True), *((part, False) for part in _parts(node))]
    return sizes[id(root)] > _EXPANDS * len(sizes)


class _Reader(READER):
    aliases = False

    def construct_document(self, node: yaml.Node) -> Any:
        repeated = _repeated(node)
        if repeated is not None and (not self.aliases or _expands(node)):
            raise NotRead(
                "this file repeats a part of itself by an alias (&name, *name), which BuildMetric "
                "does not read: write the part out in full in each place",
                repeated,
            )
        return super().construct_document(node)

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


class _StoredReader(_Reader):
    aliases = True


def _as_written(node: yaml.Node) -> None:
    if isinstance(node, yaml.ScalarNode) and node.tag != _NOTHING:
        node.tag = _TEXT


def _checked(kind: str, what: str) -> None:
    """A value that is no date or number, though it looks like one or says it is, is an error of
    the file (PyYAML lets Python's ValueError or KeyError through)."""
    tag = f"tag:yaml.org,2002:{kind}"
    read = READER.yaml_constructors[tag]

    def construct(loader: Any, node: yaml.Node) -> Any:
        try:
            return read(loader, node)
        except (ValueError, LookupError, OverflowError) as exc:
            raise NotRead(f"{str(node.value)[:40]!r} is not {what}", node) from exc

    _Reader.add_constructor(tag, construct)


_checked("bool", "true or false")
_checked("int", "a whole number that can be read")
_checked("float", "a number")
_checked("timestamp", "a date (or a date and time) there is")


class _Writer(WRITER):
    def ignore_aliases(self, data: Any) -> bool:
        """What the data shares is written out in each place."""
        return True


def load(source: bytes | str, *, stored: bool = False) -> Any:
    """What ``source`` says, as plain data. Raises ``yaml.YAMLError`` where it is not YAML, or
    not YAML read here. ``stored``: a file of the project store, which may be from before aliases
    were refused."""
    try:
        return yaml.load(source, Loader=_StoredReader if stored else _Reader)
    except RecursionError as exc:  # the reader in Python; the one in C has a limit of its own
        raise yaml.YAMLError(f"this file nests more than {_DEEPEST} levels deep") from exc


def dump(data: Any) -> str:
    """``data`` as YAML, in its own order, readable in an editor."""
    return yaml.dump(data, Dumper=_Writer, sort_keys=False, allow_unicode=True, width=100)


@lru_cache(maxsize=8)
def _parsed(source: bytes) -> Any:
    return load(source, stored=True)


def load_stored(source: bytes) -> Any:
    """``load`` of a stored file that several steps of one request read, each on its own: parsed
    once for as long as its bytes are the same. Each caller gets a copy of their own."""
    return copy.deepcopy(_parsed(source))
