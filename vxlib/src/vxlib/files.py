"""Text files written whole, and YAML documents that people and programs both change.

:func:`atomic_write` replaces a file as a whole: a reader, a crash or a power loss finds the old text or the new text,
never a part. A :class:`YamlDocument` is 1 YAML text with its name, read and written by the YAML 1.2 rules of
ruamel.yaml, so a written ``no`` or ``1e-05`` reads back the same. :meth:`YamlDocument.with_data` changes only the lines
that hold a changed value; every other line stays as the person wrote it, with its comments and its alignment."""

import copy
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
from collections.abc import Callable, Hashable, Iterator, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from functools import cached_property
from pathlib import Path
from typing import Any, Self

from ruamel.yaml import YAML
from ruamel.yaml.anchor import Anchor
from ruamel.yaml.comments import CommentedMap
from ruamel.yaml.error import MarkedYAMLError

_WORDS = re.compile(r"\s+|\S+")
_COMMENT = re.compile(r"(?<=\S) +#")  # the spaces before a comment at the end of a line
_COMMENT_TAIL = re.compile(r"(?:^|\s)#.*")

if sys.platform == "darwin":
    import fcntl

    def _to_disk(fd: int) -> None:
        """Wait until the file or folder is on the disk: on macOS, ``os.fsync`` leaves it in the drive's cache."""
        os.fsync(fd)
        with suppress(OSError):  # not every file system can do it
            fcntl.fcntl(fd, fcntl.F_FULLFSYNC)
else:
    _to_disk = os.fsync


def atomic_write(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` as UTF-8, as a whole. A file that is there keeps its mode; a new file is private
    (mode 600). Missing folders are made. It blocks for some milliseconds: in asyncio, run it in a thread."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    temp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as file:
            file.write(text)
            file.flush()
            _to_disk(file.fileno())
        if path.exists():
            shutil.copymode(path, temp)
        for wait in (0.05, 0.1, 0.2, 0.4):
            with suppress(PermissionError):  # Windows refuses while another program has the file open
                temp.replace(path)
                break
            time.sleep(wait)
        else:
            temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)  # nothing to remove after the replace
    with suppress(OSError):  # Windows cannot open a folder; elsewhere the rename is safe once the folder is on the disk
        folder = os.open(path.parent, os.O_RDONLY)
        try:
            _to_disk(folder)
        finally:
            os.close(folder)


class YamlError(ValueError):
    """YAML text that cannot be read: a syntax error, or a key that is there 2 times. ``line`` counts from 1, and is
    ``None`` when the parser gives no place."""

    def __init__(self, source: str, line: int | None, problem: str) -> None:
        super().__init__(f"{source}{'' if line is None else f' line {line}'}: {problem}")
        self.source = source
        self.line = line
        self.problem = problem


@dataclass(frozen=True)
class YamlDocument:
    """1 YAML document as a person wrote it: its ``text``, and its ``source``, the name it has in errors, such as its
    file name."""

    text: str
    source: str

    @classmethod
    def read(cls, path: Path) -> Self:
        """The document in the file at ``path``, named by the file's name."""
        return cls(path.read_text(encoding="utf-8"), path.name)

    @classmethod
    def of(cls, data: Any, source: str) -> Self:
        """A new document for ``data``: 2 spaces a level, and a list or mapping of plain values on 1 line. Data from
        :meth:`editable` keeps its comments and anchors."""
        stream = io.StringIO()
        _round_trip().dump(data, stream)
        return cls(stream.getvalue(), source)

    @cached_property
    def data(self) -> Any:
        """The document as plain data. Raises :class:`YamlError`."""
        return _parse(YAML(typ="safe", pure=True), self.text, self.source)

    def editable(self) -> Any:
        """The document as data that keeps its comments, anchors and places (``data.lc``): to see how the text is
        written, or to copy a part of it with its comments through :meth:`of`. Raises :class:`YamlError`."""
        return _parse(_round_trip(), self.text, self.source)

    def with_data(self, data: Mapping[str, Any]) -> Self:
        """This document made to hold ``data``, the whole new document. Only the lines that hold a changed value
        change: every other line stays as written, with its comments and alignment. A key that ``data`` lacks is
        removed, and a new key goes where it is in ``data``. A part that an anchor shares with other places is written
        new where it changes; the other places keep it. Raises ``ValueError`` when the text is not a YAML mapping, or
        when the new text would not hold ``data``."""
        text = self.text + ("" if not self.text or self.text.endswith("\n") else "\n")
        found = replace(self, text=text).editable()
        doc = CommentedMap() if found is None else found
        if found is None:
            doc.fa.set_block_style()  # a new text: its top level is not 1 line
        if not isinstance(doc, dict):
            raise ValueError(f"{self.source}: the text is not a YAML mapping")
        before = "" if found is None else _dumped(doc)  # the text as ruamel.yaml writes it
        doc = _merge(doc, data, _shared(doc))
        lines, old, new = (part.splitlines(keepends=True) for part in (text, before, _dumped(doc)))
        for start, stop, was, now in _edits(lines, old, new, _bare):
            mine = lines[start:stop]
            same = len(mine) == len(was) == len(now) and list(map(_squeezed, mine)) == list(map(_squeezed, was))
            lines[start:stop] = [*map(_carried, mine, was, now)] if same else now  # a changed line keeps its spaces
        result = replace(self, text="".join(lines))
        if _plain(result.data) != _plain(data):
            raise ValueError(f"{self.source}: the text cannot take this change as it is written")
        return result

    def write(self, path: Path) -> None:
        """Write the text to ``path`` as a whole (:func:`atomic_write`)."""
        atomic_write(path, self.text)


def _parse(yaml: YAML, text: str, source: str) -> Any:
    try:
        return yaml.load(text)
    except MarkedYAMLError as error:
        mark = error.problem_mark or error.context_mark
        raise YamlError(source, None if mark is None else mark.line + 1, str(error.problem or error.context)) from None


def _round_trip() -> YAML:
    yaml = YAML()
    yaml.preserve_quotes = True
    yaml.width = 4096  # no line is folded
    yaml.default_flow_style = None  # a new list or mapping of plain values goes on 1 line
    yaml.indent(mapping=2, sequence=4, offset=2)
    return yaml


def _dumped(data: Any) -> str:
    stream = io.StringIO()
    _round_trip().dump(data, stream)
    return stream.getvalue()


def _shared(doc: Any) -> set[int]:
    """The ids of the lists and mappings that are in more than 1 place: an anchor and its aliases."""
    seen: set[int] = set()
    twice: set[int] = set()
    waiting = [doc]
    while waiting:
        node = waiting.pop()
        if isinstance(node, (dict, list)):
            (twice if id(node) in seen else seen).add(id(node))
            waiting.extend(() if id(node) in twice else node.values() if isinstance(node, dict) else node)
    return twice


def _merge(old: Any, new: Any, shared: set[int]) -> Any:
    """``new``, made of the parts of ``old`` that keep their value, so that their comments and style stay. A part
    in ``shared`` is copied first: the other places that share it through an anchor keep it as it was."""
    if _plain(old) == _plain(new):  # by type too: True is not 1
        return old
    if id(old) in shared:
        old = copy.deepcopy(old)
        setattr(old, Anchor.attrib, Anchor())  # the anchor stays with the places that share the part
    if isinstance(old, CommentedMap) and isinstance(new, Mapping):
        for key in [key for key in old if key not in new]:
            del old[key]
        place = 0  # a new key goes after the last key before it in `new` that `old` has
        for key, value in new.items():
            if key not in old:
                old.insert(place, key, _merge(None, value, shared))
            elif _plain(old[key]) != _plain(value):
                old[key] = _merge(old[key], value, shared)
            place = list(old).index(key) + 1
        return old
    if isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        for index, value in enumerate(new):
            old[index] = _merge(old[index], value, shared)
        return old
    return new


def _edits[T](
    mine: Sequence[T], base: Sequence[T], theirs: Sequence[T], key: Callable[[T], Hashable]
) -> Iterator[tuple[int, int, Sequence[T], Sequence[T]]]:
    """The changes from ``base`` to ``theirs``, placed in ``mine``: ``(start, stop, base part, theirs part)``, from
    the last to the first. ``base`` is ``mine`` written another way: their items are matched by ``key``."""
    start, stop = [len(mine)] * (len(base) + 1), [len(mine)] * (len(base) + 1)  # the items of `mine` for each of `base`
    matched = SequenceMatcher(None, [key(item) for item in mine], [key(item) for item in base], autojunk=False)
    for tag, i1, i2, j1, j2 in matched.get_opcodes():
        for j in range(j1, j2):
            start[j], stop[j] = (i1 + j - j1, i1 + j - j1 + 1) if tag == "equal" else (i1, i2)
    for tag, j1, j2, k1, k2 in reversed(SequenceMatcher(None, base, theirs, autojunk=False).get_opcodes()):
        if tag != "equal":
            yield start[j1], stop[j2 - 1] if j2 > j1 else start[j1], base[j1:j2], theirs[k1:k2]


def _carried(mine: str, base: str, theirs: str) -> str:
    """The line ``mine`` with the change from ``base`` to ``theirs``. ``base`` differs from ``mine`` only in spaces:
    ``mine`` keeps its own spaces, and its comment stays at its column."""
    words = _WORDS.findall(mine)
    for start, stop, was, now in _edits(words, _WORDS.findall(base), _WORDS.findall(theirs), _squeezed):
        if "".join([*was, *now]).strip():  # a change of spaces alone keeps the spaces as written
            words[start:stop] = now
    line = "".join(words)
    if (kept := _COMMENT.search(mine)) and (found := _COMMENT.search(line)):
        line = line[: found.start()] + " " * max(1, kept.end() - 1 - found.start()) + line[found.end() - 1 :]
    return line


def _squeezed(line: str) -> str:
    return " ".join(line.split())


def _bare(line: str) -> str:
    """A line without its spaces and its comment: ruamel.yaml can move a comment to a line of its own."""
    return _squeezed(_COMMENT_TAIL.sub("", line))


def _plain(data: Any) -> str:
    return json.dumps(data, sort_keys=True, default=str)


__all__ = ["YamlDocument", "YamlError", "atomic_write"]
