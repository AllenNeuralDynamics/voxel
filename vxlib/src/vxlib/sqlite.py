"""SQLite tables whose rows are Pydantic models.

Each `DatabaseSchema` describes one file format and the SQL that creates it.
A `Database` creates the file and changes its rows. A `DatabaseReader` only reads it.
A `Table` gives the rows of one table as models. `query` runs your own SQL and gives typed rows.

Connections are kept open. Reads use their own read-only connections and the file is in WAL mode,
so a read never waits for a change. One connection makes all changes, one transaction at a time.

Values are stored by one rule, and Pydantic owns it: a value is stored as Pydantic's JSON form of it.
JSON null, true and false, numbers and strings become NULL, INTEGER, REAL and TEXT.
A field that can hold a JSON array or object is a column of JSON text. Only `bytes` differs: it is a BLOB.
So a `datetime` is text, and that text does not sort by time when only some values have a fraction of a second.
Keep a time that you sort or compare as a number in the model.
"""

import asyncio
import contextvars
import sqlite3
import threading
from collections import deque
from collections.abc import Callable, Generator, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cache
from itertools import chain
from pathlib import Path
from types import NoneType
from typing import Any, Self

from pydantic import BaseModel, TypeAdapter

from vxlib.schema import new_id


class DatabaseError(sqlite3.DatabaseError):
    """Base of the errors that this module raises itself. It is a `sqlite3.DatabaseError`, so `except sqlite3.Error`
    catches every error of a database."""


class RowNotFoundError(DatabaseError, LookupError):
    """No row has the given key."""


class ConstraintError(DatabaseError):
    """The file refused a change: NOT NULL, CHECK, FOREIGN KEY or a wrong type."""


class UniqueError(ConstraintError):
    """A key or a unique column already has that value."""


class BusyError(DatabaseError):
    """Another process held the file for longer than `timeout_s`."""


class WrongFileError(DatabaseError):
    """The file is not a database of this application, or its tables have a version that this code does not know."""


type Params = Sequence[Any] | Mapping[str, Any]
"""The values for the `?` marks (a sequence) or the `:name` marks (a mapping) of a statement."""

type _Value = int | float | str | bytes | None


@dataclass(frozen=True, slots=True)
class DatabaseSchema:
    """Only files with this application ID and version can be opened.

    `sql` runs once on an empty file, inside a transaction. It can use `new_id()` for per-file IDs.
    """

    application_id: int
    sql: str
    version: int = 1

    def __post_init__(self) -> None:
        if not 0 < self.application_id < 2**31:
            raise ValueError("application_id must be between 1 and 2**31 - 1")
        if not 0 < self.version < 2**31:
            raise ValueError("version must be between 1 and 2**31 - 1")


_NATIVE = (int, float, str, bytes, bool, NoneType)
_ANY: TypeAdapter[Any] = TypeAdapter(Any)


def _to_sql(value: Any) -> _Value:
    """Give the stored form of one value."""
    if type(value) in _NATIVE:
        return value
    value = _ANY.dump_python(value, mode="json")
    return _ANY.dump_json(value).decode() if isinstance(value, (dict, list)) else value


def _bind(params: Params) -> Sequence[_Value] | Mapping[str, _Value]:
    if isinstance(params, Mapping):
        return {name: value if type(value) in _NATIVE else _to_sql(value) for name, value in params.items()}
    return [value if type(value) in _NATIVE else _to_sql(value) for value in params]


def _is_scalar(schema: dict[str, Any], defs: dict[str, Any]) -> bool:
    """Tell if every value that fits this JSON schema is a null, a boolean, a number or a string."""
    if "$ref" in schema:
        return _is_scalar(defs[schema["$ref"].rpartition("/")[2]], defs)
    for union in ("anyOf", "oneOf", "allOf"):
        if union in schema:
            return all(_is_scalar(part, defs) for part in schema[union])
    if "enum" in schema or "const" in schema:
        return not any(isinstance(value, (dict, list)) for value in schema.get("enum", [schema.get("const")]))
    return schema.get("type") in ("null", "boolean", "integer", "number", "string")


class _Shape:
    """How one type is stored: which of its fields are JSON text, and which are BLOBs. Made once for each type."""

    def __init__(self, kind: Any) -> None:
        adapter = TypeAdapter(kind)
        self.validate = adapter.validate_python
        schema = adapter.json_schema(by_alias=False, mode="serialization")
        defs = schema.get("$defs", {})
        properties = (defs[schema["$ref"].rpartition("/")[2]] if "$ref" in schema else schema).get("properties", {})
        fields: dict[str, Any] = getattr(kind, "model_fields", {})
        self.columns, self.fields = tuple(fields), set(fields)
        self.jsons = {name for name, field in properties.items() if not _is_scalar(field, defs)}
        self.blobs = {name for name, field in fields.items() if field.annotation in (bytes, bytes | None)}

    def values(self, row: BaseModel, fields: set[str]) -> dict[str, _Value]:
        """Give the stored values of the named fields of a model."""
        data = row.model_dump(mode="json", by_alias=False, include=fields - self.blobs)
        for name in data.keys() & self.jsons:
            if data[name] is not None:
                data[name] = _ANY.dump_json(data[name]).decode()
        for name in fields & self.blobs:
            data[name] = getattr(row, name)
        return data

    def rows(self, cursor: sqlite3.Cursor, rows: list[Any]) -> list[Any]:
        """Make one object from each fetched row. A column goes to the field of the same name."""
        names = [column[0] for column in cursor.description or ()]
        jsons = self.jsons.intersection(names)
        result: list[Any] = []
        for row in rows:
            data = dict(zip(names, row, strict=True))
            for name in jsons:
                if data[name] is not None:
                    data[name] = _ANY.validate_json(data[name])
            result.append(self.validate(data, strict=False, by_name=True))
        return result


_shape = cache(_Shape)
_adapter = cache(TypeAdapter)


def _run[**P, R](call: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
    """Call sqlite3, and turn the errors that a program can handle into the errors of this module."""
    try:
        return call(*args, **kwargs)
    except sqlite3.IntegrityError as error:
        unique = error.sqlite_errorcode in (sqlite3.SQLITE_CONSTRAINT_UNIQUE, sqlite3.SQLITE_CONSTRAINT_PRIMARYKEY)
        raise (UniqueError if unique else ConstraintError)(str(error)) from error
    except sqlite3.DatabaseError as error:
        code = getattr(error, "sqlite_errorcode", 0) & 0xFF
        if code == sqlite3.SQLITE_BUSY:
            raise BusyError(str(error)) from error
        if code == sqlite3.SQLITE_NOTADB:
            raise WrongFileError(str(error)) from error
        raise


def _fetch[T](conn: sqlite3.Connection, row_type: type[T], sql: str, params: Params) -> list[T]:
    cursor = _run(conn.execute, sql, _bind(params))
    return _shape(row_type).rows(cursor, cursor.fetchall())


@contextmanager
def _scope(conn: sqlite3.Connection, begin: str, end: str, *undo: str) -> Generator[None]:
    """Run a block between `begin` and `end`. If the block or `end` fails, run `undo`."""
    _run(conn.execute, begin)
    try:
        yield
        _run(conn.execute, end)
    except BaseException:
        if conn.in_transaction:  # Not after an error that made SQLite roll back by itself (disk full, I/O).
            for sql in undo:
                conn.execute(sql)
        raise


def _refuse_event_loop(block: str) -> None:
    """Refuse a block on the thread of an event loop: all tasks share that thread, so another task would join it."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    raise RuntimeError(f"{block}() cannot run on the thread of an event loop: await read() or write() instead")


def _initialized(conn: sqlite3.Connection, path: Path, schema: DatabaseSchema) -> bool:
    """Return False only for an empty file. Reject any other application or schema version."""
    (application_id,) = _run(conn.execute, "PRAGMA application_id").fetchone()
    (version,) = conn.execute("PRAGMA user_version").fetchone()
    if not application_id and not version and not conn.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
        return False
    if application_id != schema.application_id:
        raise WrongFileError(f"{path} is not a file of this application (its application_id is {application_id:#x})")
    if version != schema.version:
        raise WrongFileError(f"{path} has version {version} of the tables; this code needs {schema.version}")
    return True


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _sql(*parts: str) -> str:
    """Join the parts of a statement. Names in it are quoted; values are never in it, they are `params`."""
    return " ".join(part for part in parts if part)


@cache
def _insert_sql(table: str, columns: tuple[str, ...], key: tuple[str, ...], taken: str) -> str:
    """Give the INSERT for these columns. `taken` says what a row with the same key does: FAIL, NOTHING or UPDATE."""
    names, marks = ", ".join(map(_quote, columns)), ", ".join(":" + column for column in columns)
    sets = ", ".join(f"{_quote(column)} = excluded.{_quote(column)}" for column in columns)
    do = {"FAIL": "", "NOTHING": "DO NOTHING", "UPDATE": f"DO UPDATE SET {sets}"}[taken]
    conflict = f"ON CONFLICT ({', '.join(map(_quote, key))}) {do}" if do else ""
    return _sql("INSERT INTO", table, f"({names}) VALUES ({marks})" if columns else "DEFAULT VALUES", conflict)


@cache
def _update_sql(table: str, columns: tuple[str, ...], where: str) -> str:
    return _sql("UPDATE", table, "SET", ", ".join(f"{_quote(column)} = :{column}" for column in columns), where)


class TableReader[M: BaseModel]:
    """The rows of one table, to read as models. Made by `DatabaseReader.table`.

    The model names the columns to read; the table may have more columns.
    `where` and `order_by` are SQL, with `?` or `:name` marks for `params`.
    """

    def __init__(self, reader: "DatabaseReader", name: str, model: type[M], key: str | tuple[str, ...]) -> None:
        self._reader = reader
        self._model = model
        self._table = _quote(name)
        self._key = (key,) if isinstance(key, str) else key
        self._marks = tuple(f"_key{i}" for i in range(len(self._key)))
        conditions = (f"{_quote(column)} = :{mark}" for column, mark in zip(self._key, self._marks, strict=True))
        self._by_key = "WHERE " + " AND ".join(conditions)
        self._columns = ", ".join(map(_quote, model.model_fields))
        self._select = _sql("SELECT", self._columns, "FROM", self._table)
        self._get = _sql(self._select, self._by_key)

    def get(self, key: object) -> M:
        """Give the row with this key. Raise `RowNotFoundError` if there is none."""
        return self._one(key, self._reader.query(self._model, self._get, self._key_params(key)))

    def first(self, where: str = "", params: Params = (), *, order_by: str = "") -> M | None:
        """Give the first row that matches, or None."""
        rows = self.select(where, params, order_by=order_by, limit=1)
        return rows[0] if rows else None

    def select(
        self, where: str = "", params: Params = (), *, order_by: str = "", limit: int | None = None, offset: int = 0
    ) -> list[M]:
        """Give the rows that match, as a list."""
        return self._reader.query(self._model, self._where(self._select, where, order_by, limit, offset), params)

    def iterate(
        self, where: str = "", params: Params = (), *, order_by: str = "", limit: int | None = None, offset: int = 0
    ) -> Iterator[M]:
        """Give the rows that match, one at a time. See `DatabaseReader.iterate`."""
        return self._reader.iterate(self._model, self._where(self._select, where, order_by, limit, offset), params)

    def count(self, where: str = "", params: Params = ()) -> int:
        """Give the number of rows that match."""
        sql = self._where(_sql("SELECT count(*) AS n FROM", self._table), where)
        return self._reader.query(dict[str, int], sql, params)[0]["n"]

    def _where(self, sql: str, where: str, order_by: str = "", limit: int | None = None, offset: int = 0) -> str:
        page = f"LIMIT {-1 if limit is None else limit:d} OFFSET {offset:d}" if limit is not None or offset else ""
        return _sql(sql, where and "WHERE " + where, order_by and "ORDER BY " + order_by, page)

    def _key_params(self, key: object) -> dict[str, object]:
        return dict(zip(self._marks, key if isinstance(key, tuple) else (key,), strict=True))

    def _one(self, key: object, rows: list[M]) -> M:
        if not rows:
            raise RowNotFoundError(f"{self._table} has no row with key {key!r}")
        return rows[0]


class Table[M: BaseModel](TableReader[M]):
    """The rows of one table, to read and to change as models. Made by `Database.table`.

    A change takes any model whose fields are columns of the table, and gives back the stored row as `M`.
    So a model without the columns that the file fills in (an automatic key, defaults) is how you insert.
    Each call is one transaction, unless it runs inside `Database.transaction`.
    """

    def __init__(self, db: "Database", name: str, model: type[M], key: str | tuple[str, ...]) -> None:
        super().__init__(db, name, model, key)
        self._db = db
        self._returning = "RETURNING " + self._columns

    def insert(self, row: BaseModel) -> M:
        """Add a row. Raise `UniqueError` if its key is taken."""
        return self._put(row, "FAIL")[0]

    def insert_ignore(self, row: BaseModel) -> M | None:
        """Add a row and give it. If a row has the same key, change nothing and give None."""
        rows = self._put(row, "NOTHING")
        return rows[0] if rows else None

    def upsert(self, row: BaseModel) -> M:
        """Add a row. If a row has the same key, set its fields to those of `row` instead."""
        return self._put(row, "UPDATE")[0]

    def insert_many(self, rows: Iterable[BaseModel]) -> int:
        """Add many rows of one model type, all or none. Give their number."""
        return self._put_many(rows, "FAIL")

    def upsert_many(self, rows: Iterable[BaseModel]) -> int:
        """Add or change many rows of one model type, all or none. Give their number."""
        return self._put_many(rows, "UPDATE")

    def update(self, key: object, changes: BaseModel) -> M:
        """Change the row with this key: set the fields that were set on `changes`. Raise `RowNotFoundError` if none."""
        shape = _shape(type(changes))
        values = shape.values(changes, changes.model_fields_set & shape.fields)
        if not values:
            return self.get(key)
        sql = _sql(_update_sql(self._table, tuple(values), self._by_key), self._returning)
        return self._one(key, self._db.execute_returning(self._model, sql, values | self._key_params(key)))

    def delete(self, key: object) -> None:
        """Remove the row with this key. Raise `RowNotFoundError` if there is none."""
        if not self._db.execute(_sql("DELETE FROM", self._table, self._by_key), self._key_params(key)):
            raise RowNotFoundError(f"{self._table} has no row with key {key!r}")

    def _put(self, row: BaseModel, taken: str) -> list[M]:
        shape = _shape(type(row))
        sql = _sql(_insert_sql(self._table, shape.columns, self._key, taken), self._returning)
        return self._db.execute_returning(self._model, sql, shape.values(row, shape.fields))

    def _put_many(self, rows: Iterable[BaseModel], taken: str) -> int:
        rows = iter(rows)
        first = next(rows, None)
        if first is None:
            return 0
        shape = _shape(type(first))
        values = (shape.values(row, shape.fields) for row in chain((first,), rows))
        return self._db.execute_many(_insert_sql(self._table, shape.columns, self._key, taken), values)


class DatabaseReader:
    """The file of an application, open to read. It never changes the file and never makes it.

    Calls are safe from many threads at once. They never wait for a change, also not for one by another process.
    Each call looks at the file first. If there is no file, or it has no tables yet, it raises `FileNotFoundError`.
    If the file was deleted and made again, the call reads the new file.
    If the file is of another application, or its tables have another version, it raises `WrongFileError`.
    """

    def __init__(self, path: str | Path, schema: DatabaseSchema, *, timeout_s: float = 5.0) -> None:
        self.path = Path(path).absolute()
        self.schema = schema
        self._timeout_s = timeout_s
        self._closed = False
        self._idle: deque[tuple[object, sqlite3.Connection]] = deque()  # Kept read connections, each with its file.
        self._pinned: dict[int, sqlite3.Connection] = {}  # Thread id -> the connection of its snapshot or transaction.
        # 2 threads: with 1 every read waits behind a long one, and more made reads slower in total (the GIL).
        self._read_lane = ThreadPoolExecutor(2, thread_name_prefix=f"{self.path.stem}-read")

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the kept connections and stop the threads. Call it last, when no other call is running."""
        self._closed = True
        self._read_lane.shutdown()
        while self._idle:
            self._idle.pop()[1].close()

    def table[M: BaseModel](self, name: str, model: type[M], *, key: str | tuple[str, ...] = "id") -> TableReader[M]:
        """Give the table `name` with rows as `model`. `key` names the column or columns that find one row."""
        return TableReader(self, name, model, key)

    def query[T](self, row_type: type[T], sql: str, params: Params = ()) -> list[T]:
        """Run SQL that reads, and give its rows as `row_type`: a model, or any type that Pydantic makes from a dict.

        A column goes to the field of the same name, so name the columns of joins and aggregates with AS.
        """
        with self._connection() as conn:
            return _fetch(conn, row_type, sql, params)

    def scalar[T](self, value_type: type[T], sql: str, params: Params = ()) -> T:
        """Run SQL that reads, and give the first column of its first row as `value_type`.

        Raise `RowNotFoundError` if there is no row.
        """
        with self._connection() as conn:
            row = _run(conn.execute, sql, _bind(params)).fetchone()
        if row is None:
            raise RowNotFoundError(f"no row for {sql!r}")
        return _adapter(value_type).validate_python(row[0], strict=False)

    def iterate[T](self, row_type: type[T], sql: str, params: Params = ()) -> Iterator[T]:
        """Run SQL that reads, and give its rows one at a time, without loading them all.

        The iterator holds a connection and a point in time until it ends: finish it or close it soon.
        """
        with self._connection() as conn:
            cursor = _run(conn.execute, sql, _bind(params))
            try:
                while rows := cursor.fetchmany(1000):
                    yield from _shape(row_type).rows(cursor, rows)
            finally:
                cursor.close()

    @contextmanager
    def snapshot(self) -> Generator[None]:
        """Make all reads of this thread in the block see the file at one point in time.

        Not on the thread of an event loop: there, use `read`.
        """
        _refuse_event_loop("snapshot")
        me = threading.get_ident()
        if me in self._pinned:  # Inside a snapshot or a transaction already: that one stays in charge.
            yield
            return
        with self._connection() as conn, _scope(conn, "BEGIN", "COMMIT", "ROLLBACK"):
            conn.execute("PRAGMA user_version").fetchone()  # A read: it sets the point in time now, not later.
            self._pinned[me] = conn
            try:
                yield
            finally:
                del self._pinned[me]

    async def read[**P, R](self, fn: Callable[P, R], /, *args: P.args, **kwargs: P.kwargs) -> R:
        """Run `fn(*args, **kwargs)` on a reader thread, inside a snapshot. This is how asyncio code reads."""

        def call() -> R:
            with self.snapshot():
                return fn(*args, **kwargs)

        self._refuse_closed()
        return await asyncio.get_running_loop().run_in_executor(self._read_lane, contextvars.copy_context().run, call)

    @contextmanager
    def _connection(self) -> Generator[sqlite3.Connection]:
        """Lend the connection of this thread's snapshot or transaction, or else a kept read connection."""
        conn = self._pinned.get(threading.get_ident())
        if conn is not None:
            yield conn
            return
        self._refuse_closed()
        file = self._file()
        try:
            kept_file, conn = self._idle.popleft()
            if kept_file != file or conn.execute("PRAGMA user_version").fetchone() != (self.schema.version,):
                conn.close()  # It reads a file that was deleted, or whose tables were changed.
                conn = self._open()
        except IndexError:
            conn = self._open()
        try:
            yield conn
        finally:
            self._idle.append((file, conn))

    def _refuse_closed(self) -> None:
        if self._closed:
            raise sqlite3.ProgrammingError("Cannot operate on a closed database.")

    def _file(self) -> object:
        """Identify the file that the path names now. Raise `FileNotFoundError` if there is none."""
        stat = self.path.stat()
        return stat.st_dev, stat.st_ino

    def _open(self) -> sqlite3.Connection:
        uri = f"{self.path.as_uri()}?mode=ro"
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=self._timeout_s, autocommit=True, check_same_thread=False)
        except sqlite3.OperationalError:
            self.path.stat()  # Raises `FileNotFoundError` if the file was deleted just now.
            raise
        try:
            self._check(conn)
        except BaseException:
            conn.close()
            raise
        return conn

    def _check(self, conn: sqlite3.Connection) -> None:
        if not _initialized(conn, self.path, self.schema):
            raise FileNotFoundError(f"{self.path} has no tables yet")


class Database(DatabaseReader):
    """The file of an application, open to read and to change.

    Opening creates the folder and initializes an empty database atomically. A file belonging to
    another application or schema version raises `WrongFileError` and stays as it is.
    One change runs at a time. Reads do not wait for it, and see it only when it is complete.
    A complete change is synced to the disk before the call returns (`synchronous = FULL`).
    With `foreign_keys=False` the file does not check references: for a copy that gets rows in any order.
    """

    def __init__(
        self, path: str | Path, schema: DatabaseSchema, *, timeout_s: float = 5.0, foreign_keys: bool = True
    ) -> None:
        super().__init__(path, schema, timeout_s=timeout_s)
        self._lock = threading.Lock()
        self._write_lane = ThreadPoolExecutor(1, thread_name_prefix=f"{self.path.stem}-write")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._writer = sqlite3.connect(self.path, timeout=timeout_s, autocommit=True, check_same_thread=False)
        try:
            self._prepare(foreign_keys)
        except BaseException:
            self._writer.close()
            raise

    def close(self) -> None:
        """Close the kept connections and stop the threads. Call it last, when no other call is running."""
        self._write_lane.shutdown()
        super().close()
        self._writer.close()

    def table[M: BaseModel](self, name: str, model: type[M], *, key: str | tuple[str, ...] = "id") -> Table[M]:
        """Give the table `name` with rows as `model`. `key` names the column or columns that find one row."""
        return Table(self, name, model, key)

    def execute(self, sql: str, params: Params = ()) -> int:
        """Run one statement that changes the file. Give the number of rows that it changed."""
        return self._change(lambda conn: _run(conn.execute, sql, _bind(params)).rowcount)

    def execute_many(self, sql: str, params: Iterable[Params]) -> int:
        """Run one statement once for each item of `params`, all or none. Give the number of rows that it changed."""
        return self._change(lambda conn: _run(conn.executemany, sql, map(_bind, params)).rowcount)

    def execute_returning[T](self, row_type: type[T], sql: str, params: Params = ()) -> list[T]:
        """Run one statement that changes the file and has a RETURNING clause. Give its rows as `row_type`."""
        return self._change(lambda conn: _fetch(conn, row_type, sql, params))

    @contextmanager
    def transaction(self) -> Generator[None]:
        """Make the changes of this thread in the block one change: all of them are applied, or none.

        Reads of this thread in the block see the changes of the block. Other threads wait to change the file.
        A block inside a block is a part that can fail alone: its changes are undone and the outer block goes on.
        Not on the thread of an event loop: there, use `write`.
        """
        _refuse_event_loop("transaction")
        with self._transaction():
            yield

    @contextmanager
    def _transaction(self) -> Generator[None]:
        me, conn = threading.get_ident(), self._writer
        if me in self._pinned:
            with _scope(self._pinned[me], "SAVEPOINT part", "RELEASE part", "ROLLBACK TO part", "RELEASE part"):
                yield
            return
        with self._lock, _scope(conn, "BEGIN IMMEDIATE", "COMMIT", "ROLLBACK"):
            self._check(conn)
            self._pinned[me] = conn
            try:
                yield
            finally:
                del self._pinned[me]

    async def write[**P, R](self, fn: Callable[P, R], /, *args: P.args, **kwargs: P.kwargs) -> R:
        """Run `fn(*args, **kwargs)` on the writer thread, inside a transaction. This is how asyncio code changes it.

        Calls run one at a time, in the order they were made.
        If the task is cancelled before `fn` starts, `fn` never runs.
        If it is cancelled while `fn` runs, `fn` finishes and its changes are kept; the task does not get the result.
        """

        def call() -> R:
            with self._transaction():
                return fn(*args, **kwargs)

        self._refuse_closed()
        return await asyncio.get_running_loop().run_in_executor(self._write_lane, contextvars.copy_context().run, call)

    def _change[R](self, work: Callable[[sqlite3.Connection], R]) -> R:
        """Run one changing statement: in the block of this thread if it has one, else as its own transaction."""
        conn = self._pinned.get(threading.get_ident())
        if conn is not None:
            return work(conn)
        with self._transaction():
            return work(self._writer)

    def _file(self) -> object:
        return None  # The file is ours: nobody replaces it while we are open.

    def _prepare(self, foreign_keys: bool) -> None:
        """Validate before changing the journal mode. Only an empty file needs initialization."""
        conn, schema = self._writer, self.schema
        with _scope(conn, "BEGIN", "COMMIT", "ROLLBACK"):
            empty = not _initialized(conn, self.path, schema)
        (mode,) = _run(conn.execute, "PRAGMA journal_mode = WAL").fetchone()
        if mode != "wal":
            raise DatabaseError(f"{self.path} cannot be in WAL mode (it is in {mode} mode)")
        conn.execute("PRAGMA synchronous = FULL")
        conn.execute(f"PRAGMA foreign_keys = {foreign_keys:d}")
        if empty:
            with _scope(conn, "BEGIN IMMEDIATE", "COMMIT", "ROLLBACK"):
                # Another process may have initialized the file while we waited for the write lock.
                if not _initialized(conn, self.path, schema):
                    conn.create_function("new_id", 0, new_id)
                    _run(conn.executescript, schema.sql)
                    conn.execute(f"PRAGMA application_id = {schema.application_id}")
                    conn.execute(f"PRAGMA user_version = {schema.version}")


__all__ = [
    "BusyError",
    "ConstraintError",
    "Database",
    "DatabaseError",
    "DatabaseReader",
    "DatabaseSchema",
    "Params",
    "RowNotFoundError",
    "Table",
    "TableReader",
    "UniqueError",
    "WrongFileError",
]
