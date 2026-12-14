"""The files that Voxel keeps for itself: YAML loaded with checks and saved with its comments, files written whole,
and SQLite files.

:class:`Database` is the 1 way Voxel opens a SQLite file: WAL mode, a busy timeout, full sync, and a
:class:`DatabaseSchema` that names the file's kind and brings its tables up to date. Each kind of file has its own
``application_id``, so code never opens a file of another kind. 1 process writes each file; others read it."""

import io
import os
import sqlite3
import tempfile
import time
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.emitter import RoundTripEmitter
from ruamel.yaml.error import MarkedYAMLError
from ruamel.yaml.events import MappingEndEvent

_REPLACE_ATTEMPTS = 5
_REPLACE_BASE_DELAY_S = 0.05


def _replace_with_retry(source: Path, target: Path) -> None:
    """Replace ``target`` with ``source``, retrying transient sharing violations.

    Windows refuses a replace while any process holds ``target`` open without
    ``FILE_SHARE_DELETE``. Antivirus, the search indexer, and backup agents all
    do so for a few milliseconds after a file is written, which makes a
    single-attempt replace unreliable there. POSIX renames never fail this way,
    so the first attempt always succeeds and this costs nothing.

    ``ERROR_ACCESS_DENIED`` (5) and ``ERROR_SHARING_VIOLATION`` (32) both surface
    as ``PermissionError``. Delays double, giving up after ~750 ms.
    """
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            source.replace(target)
            return
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(_REPLACE_BASE_DELAY_S * 2**attempt)


def atomic_write(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` atomically and durably.

    Writes to a temp file in the same directory, fsyncs it, then atomically
    replaces ``path`` so readers see either the old contents or the new ones,
    never a partial write. The parent directory is fsynced afterward so the
    rename itself survives power loss (POSIX only). The temp file is removed
    if anything fails before the replace.

    Blocks briefly if the replace hits a transient sharing violation, so call it
    off the event loop (e.g. via ``asyncio.to_thread``).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp)
    try:
        # newline="" keeps output byte-deterministic (no Windows \n -> \r\n translation).
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        _replace_with_retry(tmp_path, path)
        try:
            dir_fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass  # non-POSIX (e.g. Windows): directory fsync unsupported
    finally:
        tmp_path.unlink(missing_ok=True)  # no-op after a successful replace; cleanup on failure


class _FlowMapEmitter(RoundTripEmitter):
    """Pad non-empty flow mappings as ``{ key: value }``."""

    def expect_first_flow_mapping_key(self) -> None:
        if isinstance(self.event, MappingEndEvent):
            super().expect_first_flow_mapping_key()
            return

        if self.canonical or self.column > self.best_width:
            self.write_indent()
        else:
            self.write_indicator(" ", False, whitespace=True)

        if not self.canonical and self.check_simple_key():
            self.states.append(self.expect_flow_mapping_simple_value)
            self.expect_node(mapping=True, simple_key=True)
        else:
            self.write_indicator("?", True)
            self.states.append(self.expect_flow_mapping_value)
            self.expect_node(mapping=True)

    def expect_flow_mapping_key(self) -> None:
        if isinstance(self.event, MappingEndEvent) and not self.canonical and self.flow_context[-1] != "":
            self.write_indicator(" ", False, whitespace=True)
        super().expect_flow_mapping_key()


def _load(path: Path, reader: YAML) -> Any:
    try:
        return reader.load(path.read_text(encoding="utf-8"))
    except MarkedYAMLError as exc:
        mark = exc.problem_mark or exc.context_mark
        line = f" line {mark.line + 1}" if mark is not None else ""
        raise ValueError(f"{path.name}{line}: {exc.problem or exc.context}") from None  # the same error, in 1 line


def load_yaml(path: Path) -> Any:
    """Parse a YAML file as plain data; repeated keys and syntax errors raise a one-line ``ValueError``.

    Reading uses the same YAML 1.2 rules and Python parser as :func:`save_yaml`, so saved values such as
    ``no`` or ``1e-05`` load back unchanged.
    """
    return _load(path, YAML(typ="safe", pure=True))


def load_editable_yaml(path: Path) -> Any:
    """Parse a YAML file to change or copy it: the data keeps its comments and anchors, so :func:`update_yaml`
    writes them back. Errors raise like :func:`load_yaml`."""
    return _load(path, _round_trip())


def load_and_validate_yaml[T: BaseModel](path: Path, model_cls: type[T]) -> T:
    """Load and validate a YAML file into ``model_cls``."""
    if not path.exists():
        raise FileNotFoundError(f"No {model_cls.__name__} found at {path}")
    return model_cls.model_validate(load_yaml(path))


def _apply_collection_style(value: Any, *, inline_limit: int = 100) -> Any:
    """Inline short scalar collections and use block style for larger ones."""
    if isinstance(value, dict):
        node = value if isinstance(value, CommentedMap) else CommentedMap(value)
        for key in list(node):
            node[key] = _apply_collection_style(node[key], inline_limit=inline_limit)

        comments = node.ca.comment or node.ca.items or node.ca.end
        scalar_only = all(not isinstance(item, (dict, list)) for item in node.values())
        estimated_length = 2 + sum(len(str(key)) + len(str(item)) + 4 for key, item in node.items())
        if not comments and scalar_only and len(node) <= 4 and estimated_length <= inline_limit:
            node.fa.set_flow_style()
        elif not comments:
            node.fa.set_block_style()
        return node

    if isinstance(value, list):
        node = value if isinstance(value, CommentedSeq) else CommentedSeq(value)
        for index, item in enumerate(node):
            node[index] = _apply_collection_style(item, inline_limit=inline_limit)

        comments = node.ca.comment or node.ca.items or node.ca.end
        scalar_only = all(not isinstance(item, (dict, list)) for item in node)
        estimated_length = 2 + sum(len(str(item)) + 2 for item in node)
        if not comments and scalar_only and len(node) <= 8 and estimated_length <= inline_limit:
            node.fa.set_flow_style()
        elif not comments:
            node.fa.set_block_style()
        return node

    return value


def _merge(dst: Any, src: Any) -> Any:
    if dst == src:
        return dst
    if isinstance(dst, dict) and isinstance(src, dict):
        for key in [key for key in dst if key not in src]:
            del dst[key]
        for key, value in src.items():
            dst[key] = _merge(dst.get(key), value)
        return dst
    return src


def _round_trip() -> YAML:
    rt = YAML()
    rt.Emitter = _FlowMapEmitter
    rt.default_flow_style = None
    rt.preserve_quotes = True
    rt.width = 120
    return rt


def _dump(path: Path, rt: YAML, data: Any) -> None:
    buffer = io.StringIO()
    rt.dump(_apply_collection_style(data), buffer)
    atomic_write(path, buffer.getvalue())


def save_yaml(path: Path, model: BaseModel) -> None:
    """Write a model as YAML while preserving comments and formatting from an existing file."""
    rt = _round_trip()
    data: Any = model.model_dump(mode="json", exclude_none=True)
    if path.exists():
        data = _merge(rt.load(path.read_text(encoding="utf-8")), data)
    _dump(path, rt, data)


def update_yaml(path: Path, updates: Mapping[str, Any]) -> None:
    """Set top-level keys of a YAML file while preserving the comments and formatting of the rest.

    A missing file is created.
    """
    rt = _round_trip()
    data: Any = (rt.load(path.read_text(encoding="utf-8")) if path.exists() else None) or {}
    for key, value in updates.items():
        data[key] = _merge(data.get(key), value)
    _dump(path, rt, data)


class DatabaseError(RuntimeError):
    """A SQLite file of another kind, or with a newer schema than this package knows."""


@dataclass(frozen=True)
class DatabaseSchema:
    """A kind of SQLite file: its name for messages, its ``application_id``, and its migrations. Migration ``n``
    (counted from 1) brings a file from schema version ``n - 1`` to ``n``."""

    name: str
    application_id: int
    migrations: tuple[str, ...]

    @property
    def version(self) -> int:
        """The latest schema version."""
        return len(self.migrations)


class Database:
    """Short-lived connections to 1 SQLite file of ``schema``, all set up the same way. Opening it makes the file,
    or brings its tables up to date."""

    def __init__(self, path: Path | str, schema: DatabaseSchema, *, timeout_s: float = 5.0) -> None:
        if timeout_s <= 0:
            raise ValueError("timeout_s must be positive")
        self.path = Path(path)
        self.schema = schema
        self._timeout_s = timeout_s
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def connect(self) -> sqlite3.Connection:
        """Return a connection configured for explicit transaction control."""
        connection = sqlite3.connect(self.path, timeout=self._timeout_s, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(f"PRAGMA busy_timeout = {round(self._timeout_s * 1_000)}")
        connection.execute("PRAGMA synchronous = FULL")
        return connection

    @contextmanager
    def transaction(self) -> Generator[sqlite3.Connection]:
        """Run one immediate write transaction and always close its connection."""
        connection = self.connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
        except BaseException:
            connection.rollback()
            raise
        else:
            connection.commit()
        finally:
            connection.close()

    def _initialize(self) -> None:
        """Make the file, or bring its tables up to date. The version is read inside the write transaction that
        applies the migrations, so 2 programs that open a new file at once apply each migration 1 time."""
        connection = self.connect()
        try:
            journal_mode = str(connection.execute("PRAGMA journal_mode = WAL").fetchone()[0])
            if journal_mode.lower() != "wal":
                raise RuntimeError(f"could not enable WAL mode for {self.path}: {journal_mode}")
            connection.execute("BEGIN IMMEDIATE")
            try:
                self._migrate(connection)
            except BaseException:
                connection.rollback()
                raise
            connection.commit()
        finally:
            connection.close()

    def _migrate(self, connection: sqlite3.Connection) -> None:
        """Check that the file is of this schema and not newer, then apply each migration it lacks."""
        schema = self.schema
        application_id = int(connection.execute("PRAGMA application_id").fetchone()[0])
        if application_id not in {0, schema.application_id}:
            raise DatabaseError(f"{self.path} is not a {schema.name} file")
        current = int(connection.execute("PRAGMA user_version").fetchone()[0])
        if current > schema.version:
            raise DatabaseError(
                f"{self.path} uses schema version {current}; this package supports through {schema.version}"
            )
        if application_id == 0:
            connection.execute(f"PRAGMA application_id = {schema.application_id}")
        for version in range(current + 1, schema.version + 1):
            for statement in _statements(schema.migrations[version - 1]):
                connection.execute(statement)
            connection.execute(f"PRAGMA user_version = {version}")


def _statements(sql: str) -> list[str]:
    """The statements of a migration, 1 at a time, so they run inside the transaction that its caller holds."""
    found: list[str] = []
    buffer = ""
    for line in sql.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            found.append(buffer)
            buffer = ""
    if buffer.strip() and not all(line.strip().startswith("--") or not line.strip() for line in buffer.splitlines()):
        raise ValueError(f"a migration ends with an incomplete statement: {buffer.strip()[:80]}")
    return found


def read_only(path: Path) -> sqlite3.Connection:
    """A connection that reads the file at ``path`` and never changes it, such as a file that another process
    writes. Close it after use."""
    connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


__all__ = [
    "Database",
    "DatabaseError",
    "DatabaseSchema",
    "atomic_write",
    "load_and_validate_yaml",
    "load_editable_yaml",
    "load_yaml",
    "read_only",
    "save_yaml",
    "update_yaml",
]
