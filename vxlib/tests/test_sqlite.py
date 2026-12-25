"""Tests of what vxlib.sqlite promises, by what a caller can see."""

import asyncio
import sqlite3
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from functools import partial
from typing import Any, TypedDict, assert_type
from uuid import UUID

import pytest
from pydantic import BaseModel, ValidationError
from vxlib.sqlite import (
    BusyError,
    ConstraintError,
    Database,
    DatabaseReader,
    DatabaseSchema,
    RowNotFoundError,
    Table,
    TableReader,
    UniqueError,
    WrongFileError,
)

TABLES = """
CREATE TABLE item (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, made TEXT NOT NULL, color TEXT NOT NULL,
    price TEXT NOT NULL, day TEXT, ref TEXT, active INTEGER NOT NULL, ratio REAL NOT NULL,
    tags TEXT NOT NULL, attrs TEXT NOT NULL, address TEXT, data BLOB, note TEXT NOT NULL DEFAULT 'none'
) STRICT;
CREATE TABLE part (
    item INTEGER NOT NULL REFERENCES item (id), slot INTEGER NOT NULL, label TEXT NOT NULL, PRIMARY KEY (item, slot)
) STRICT;
CREATE TABLE log (id INTEGER PRIMARY KEY, text TEXT NOT NULL) STRICT;
"""
APP = 0x526F774C
SCHEMA = DatabaseSchema(APP, TABLES, version=2)
MADE = datetime(2024, 5, 6, 7, 8, 9, 123456, tzinfo=UTC)
ADD_LOG = "INSERT INTO log (text) VALUES (?)"
STORED = """
SELECT tags, address, price, color, note,
    typeof(made) AS made, typeof(active) AS active, typeof(ratio) AS ratio, typeof(data) AS data
FROM item
"""


class Color(StrEnum):
    RED = "red"
    BLUE = "blue"


class Address(BaseModel, frozen=True, extra="forbid"):
    city: str
    zip: str | None = None


class NewItem(BaseModel, frozen=True, extra="forbid"):
    name: str
    made: datetime = MADE
    color: Color = Color.RED
    price: Decimal = Decimal(0)
    day: date | None = None
    ref: UUID | None = None
    active: bool = True
    ratio: float = 0.5
    tags: list[str] = []
    attrs: dict[str, int] = {}
    address: Address | None = None
    data: bytes | None = None


class Item(NewItem, frozen=True):
    id: int


class ItemChange(BaseModel):
    name: str | None = None
    tags: list[str] | None = None
    address: Address | None = None


class Part(BaseModel, frozen=True):
    item: int
    slot: int
    label: str


class Log(BaseModel, frozen=True):
    id: int
    text: str


class NameCount(TypedDict):
    name: str
    parts: int


@dataclass(frozen=True)
class NameOnly:
    name: str


@pytest.fixture
def path(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture
def db(path):
    with Database(path, SCHEMA) as database:
        yield database


@pytest.fixture
def items(db):
    return db.table("item", Item)


def texts(source: DatabaseReader) -> list[str]:
    return [row.text for row in source.table("log", Log).select(order_by="id")]


# --- Rows and values ---


def test_insert_gives_the_stored_row_and_every_value_comes_back(db: Database):
    items = db.table("item", Item)
    new = NewItem(
        name="bolt",
        color=Color.BLUE,
        price=Decimal("9.99"),
        day=date(2024, 5, 6),
        ref=UUID(int=7),
        active=False,
        ratio=0.1 + 0.2,
        tags=["a", "b"],
        attrs={"x": 1},
        address=Address(city="Oslo"),
        data=b"\xff\x00\xfe",
    )
    item = items.insert(new)
    assert_type(item, Item)
    assert item == Item(id=1, **new.model_dump())
    assert items.get(1) == item
    stored = db.query(dict[str, Any], STORED)
    assert stored == [
        {
            "tags": '["a","b"]',
            "address": '{"city":"Oslo","zip":null}',
            "price": "9.99",
            "color": "blue",
            "note": "none",
            "made": "text",
            "active": "integer",
            "ratio": "real",
            "data": "blob",
        }
    ]


def test_none_is_null_in_every_column(db: Database, items: Table[Item]):
    assert items.insert(NewItem(name="bare")).address is None
    assert db.query(dict[str, Any], "SELECT address, data, day FROM item") == [
        {"address": None, "data": None, "day": None}
    ]


def test_params_follow_the_same_rule_as_fields(db: Database, items: Table[Item]):
    items.insert(NewItem(name="bolt", color=Color.BLUE))
    assert [item.name for item in items.select("made = ? AND color = ?", [MADE, Color.BLUE])] == ["bolt"]
    row = db.query(dict[str, Any], "SELECT :day AS day, :tags AS tags", {"day": date(2024, 1, 2), "tags": ["a"]})[0]
    assert row == {"day": "2024-01-02", "tags": '["a"]'}


def test_a_row_that_does_not_fit_the_model_raises_validation_error(db: Database, items: Table[Item]):
    db.execute(
        "INSERT INTO item (name, made, color, price, active, ratio, tags, attrs) VALUES ('x', 'no', 1, 1, 1, 1, 1, 1)"
    )
    with pytest.raises(ValidationError):
        items.get(1)


# --- One table ---


def test_missing_key_raises_not_found(items: Table[Item]):
    with pytest.raises(RowNotFoundError):
        items.get(5)
    with pytest.raises(RowNotFoundError):
        items.update(5, ItemChange(name="x"))
    with pytest.raises(LookupError):
        items.delete(5)


def test_constraints_raise_their_errors_and_change_nothing(db: Database, items: Table[Item]):
    items.insert(NewItem(name="bolt"))
    with pytest.raises(UniqueError):
        items.insert(NewItem(name="bolt"))
    with pytest.raises(ConstraintError):
        db.table("part", Part).insert(Part(item=99, slot=1, label="orphan"))
    with pytest.raises(ConstraintError):
        db.execute("INSERT INTO log (text) VALUES (NULL)")
    with pytest.raises(ConstraintError):
        db.execute("INSERT INTO log (id, text) VALUES ('one', 'wrong type')")
    assert (items.count(), db.table("part", Part).count(), texts(db)) == (1, 0, [])


def test_update_sets_only_the_fields_that_were_set(items: Table[Item]):
    item = items.insert(NewItem(name="bolt", tags=["a"], address=Address(city="Oslo")))
    assert items.update(item.id, ItemChange(tags=["b"])) == item.model_copy(update={"tags": ["b"]})
    assert items.update(item.id, ItemChange(address=None)).address is None
    assert items.update(item.id, ItemChange()) == items.get(item.id)


def test_upsert_adds_or_replaces_by_key(items: Table[Item]):
    item = items.upsert(Item(id=3, name="bolt"))
    assert items.upsert(item.model_copy(update={"name": "nut"})) == Item(id=3, name="nut")
    assert items.upsert_many([Item(id=3, name="pin"), Item(id=4, name="rod")]) == 2
    assert [item.name for item in items.select(order_by="id")] == ["pin", "rod"]


def test_delete_removes_the_row(items: Table[Item]):
    item = items.insert(NewItem(name="bolt"))
    items.delete(item.id)
    assert items.count() == 0


def test_select_first_count_and_iterate(items: Table[Item]):
    assert items.insert_many(NewItem(name=f"n{i:04}", ratio=i) for i in range(2500)) == 2500
    assert items.insert_many([]) == 0
    assert items.count("ratio >= :low", {"low": 2000}) == 500
    page = items.select("ratio < ?", [100], order_by="ratio DESC", limit=3, offset=1)
    assert [item.name for item in page] == ["n0098", "n0097", "n0096"]
    assert len(items.select(offset=2490)) == 10
    first = items.first("ratio > ?", [5], order_by="ratio")
    assert first is not None
    assert first.name == "n0006"
    assert items.first("ratio < 0") is None
    rows = items.iterate(order_by="id")
    assert_type(rows, Iterator[Item])
    assert sum(1 for _ in rows) == 2500


def test_insert_many_is_all_or_none(items: Table[Item]):
    with pytest.raises(UniqueError):
        items.insert_many(NewItem(name=name) for name in ["a", "b", "a", "c"])
    assert items.count() == 0


def test_compound_key(db: Database, items: Table[Item]):
    parts = db.table("part", Part, key=("item", "slot"))
    item = items.insert(NewItem(name="bolt"))
    parts.insert(Part(item=item.id, slot=2, label="head"))
    assert parts.update((item.id, 2), Part.model_construct(label="thread")).label == "thread"
    parts.delete((item.id, 2))
    with pytest.raises(RowNotFoundError):
        parts.get((item.id, 2))


# --- Your own SQL ---


def test_query_gives_typed_rows_for_any_type_made_from_a_dict(db: Database, items: Table[Item]):
    item = items.insert(NewItem(name="bolt"))
    db.execute_many("INSERT INTO part VALUES (?, ?, ?)", [(item.id, slot, "p") for slot in range(3)])
    sql = "SELECT item.name AS name, count(*) AS parts FROM item JOIN part ON part.item = item.id GROUP BY item.id"
    counts = db.query(NameCount, sql)
    assert_type(counts, list[NameCount])
    assert counts == [{"name": "bolt", "parts": 3}]
    assert db.query(NameOnly, "SELECT name FROM item") == [NameOnly("bolt")]
    assert db.table("item", ItemChange).get(item.id).name == "bolt"  # A model with fewer fields than the table.


def test_execute_forms(db: Database):
    assert db.execute(ADD_LOG, ["a"]) == 1
    assert db.execute_many(ADD_LOG, (["b"], ["c"])) == 2
    assert db.execute("UPDATE log SET text = upper(text) WHERE id > :id", {"id": 1}) == 2
    gone = db.execute_returning(Log, "DELETE FROM log WHERE id < ? RETURNING id, text", [3])
    assert gone == [Log(id=1, text="a"), Log(id=2, text="B")]
    assert texts(db) == ["C"]


# --- Transactions and snapshots ---


def test_transaction_is_all_or_none_and_a_part_can_fail_alone(db: Database):
    def fail_inside() -> None:
        with db.transaction():
            db.execute(ADD_LOG, ["lost"])
            raise RuntimeError("stop")

    with pytest.raises(RuntimeError, match="stop"):
        fail_inside()
    assert texts(db) == []
    with db.transaction():
        db.execute(ADD_LOG, ["kept"])
        with pytest.raises(RuntimeError, match="stop"):
            fail_inside()
        assert texts(db) == ["kept"]  # The block reads its own changes.
        seen_by_others = threading.Thread(target=lambda: seen.extend(texts(db)))
        seen: list[str] = ["marker"]
        seen_by_others.start()
        seen_by_others.join()
    assert seen == ["marker"]
    assert texts(db) == ["kept"]


def test_snapshot_reads_one_point_in_time(db: Database):
    with db.snapshot():
        assert texts(db) == []
        other = threading.Thread(target=db.execute, args=(ADD_LOG, ["later"]))
        other.start()
        other.join()
        assert texts(db) == []
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            db.execute(ADD_LOG, ["refused"])
    assert texts(db) == ["later"]


def test_many_threads_read_while_one_changes(db: Database):
    db.execute_many(ADD_LOG, ([str(i)] for i in range(100)))
    logs, failures = db.table("log", Log), []

    def read() -> None:
        try:
            for i in range(300):
                assert logs.get(i % 100 + 1).text == str(i % 100)
                assert len(logs.select(limit=100)) == 100
        except BaseException as error:
            failures.append(error)

    threads = [threading.Thread(target=read) for _ in range(8)]
    for thread in threads:
        thread.start()
    for i in range(300):
        db.execute(ADD_LOG, [f"more {i}"])
    for thread in threads:
        thread.join()
    assert failures == []
    assert logs.count() == 400


def test_busy_file_raises_busy_and_reads_go_on(path):
    with Database(path, SCHEMA, timeout_s=0.05) as db:
        other = sqlite3.connect(path, autocommit=True)
        other.execute("BEGIN IMMEDIATE")
        other.execute(ADD_LOG, ["theirs"])
        with pytest.raises(BusyError):
            db.execute(ADD_LOG, ["ours"])
        assert texts(db) == []
        other.execute("COMMIT")
        other.close()
        assert texts(db) == ["theirs"]


# --- Files ---


@pytest.mark.parametrize(
    ("sql", "error"),
    [
        ("INSERT INTO nowhere VALUES (1);", sqlite3.OperationalError),
        ("INSERT INTO part VALUES (99, 1, 'orphan');", ConstraintError),
    ],
)
def test_failed_initialization_leaves_no_tables(path, sql, error):
    with pytest.raises(error):
        Database(path, DatabaseSchema(APP, TABLES + sql))
    with Database(path, SCHEMA) as db:
        assert texts(db) == []


def make_other_application(path) -> None:
    with sqlite3.connect(path) as raw:
        raw.execute("CREATE TABLE theirs (x)")
    raw.close()


def make_other_version(path, version: int) -> None:
    with Database(path, DatabaseSchema(APP, TABLES, version=version)) as db:
        db.execute(ADD_LOG, ["kept"])


def make_not_a_database(path) -> None:
    path.write_bytes(b"this is not a database file, it is a note that is longer than one header" * 10)


@pytest.mark.parametrize(
    "make",
    [
        make_other_application,
        partial(make_other_version, version=1),
        partial(make_other_version, version=3),
        make_not_a_database,
    ],
)
def test_a_wrong_file_is_refused_and_not_changed(path, make):
    make(path)
    before = path.read_bytes()
    with pytest.raises(WrongFileError):
        Database(path, SCHEMA)
    reader = DatabaseReader(path, SCHEMA)
    with pytest.raises(WrongFileError):
        texts(reader)
    reader.close()
    assert path.read_bytes() == before
    assert sorted(file.name for file in path.parent.iterdir()) in (["app.db"], ["app.db", "app.db-shm", "app.db-wal"])


@pytest.mark.parametrize("version", [1, 3])
def test_an_open_database_refuses_a_different_version(path, version):
    with Database(path, SCHEMA) as db:
        raw = sqlite3.connect(path)
        raw.execute(f"PRAGMA user_version = {version}")
        raw.close()
        with pytest.raises(WrongFileError):
            db.execute(ADD_LOG, ["too late"])
        with pytest.raises(WrongFileError):
            texts(db)
    with sqlite3.connect(path) as raw:
        assert raw.execute("SELECT count(*) FROM log").fetchone() == (0,)
    raw.close()


def test_schema_refuses_an_application_id_that_cannot_mark_a_file():
    with pytest.raises(ValueError, match="application_id"):
        DatabaseSchema(0, TABLES)


def test_reader_starts_before_the_file_and_follows_a_new_file(path):
    with DatabaseReader(path, SCHEMA) as reader:
        logs = reader.table("log", Log)
        assert_type(logs, TableReader[Log])
        with pytest.raises(FileNotFoundError):
            logs.count()
        path.touch()
        with pytest.raises(FileNotFoundError, match="no tables yet"):
            logs.count()
        with Database(path, SCHEMA) as db:
            db.execute(ADD_LOG, ["old"])
        assert texts(reader) == ["old"]
        for file in list(path.parent.iterdir()):
            file.unlink()
        with pytest.raises(FileNotFoundError):
            logs.count()
        with Database(path, SCHEMA) as db:
            db.execute(ADD_LOG, ["new"])
            assert texts(reader) == ["new"]
            with pytest.raises(sqlite3.OperationalError, match="readonly"):
                reader.query(Log, "DELETE FROM log RETURNING id, text")
            with reader.snapshot():
                db.execute(ADD_LOG, ["newer"])
                assert texts(reader) == ["new"]
            assert texts(reader) == ["new", "newer"]


# --- asyncio ---


class Gate:
    """A change that waits inside its transaction until the test lets it go on."""

    def __init__(self, db: Database) -> None:
        self.db, self.started, self.open = db, threading.Event(), threading.Event()

    def change(self, text: str) -> str:
        self.db.execute(ADD_LOG, [text])
        self.started.set()
        assert self.open.wait(10)
        return text

    async def run(self, text: str) -> asyncio.Task[str]:
        task = asyncio.create_task(self.db.write(self.change, text))
        assert await asyncio.to_thread(self.started.wait, 10)
        return task


async def test_async_calls_are_typed_and_changes_are_applied_in_the_order_asked(db: Database):
    logs = db.table("log", Log)
    counts = await asyncio.gather(*(db.write(db.execute, ADD_LOG, [str(i)]) for i in range(300)))
    assert counts == [1] * 300
    assert await db.read(texts, db) == [str(i) for i in range(300)]
    assert_type(await db.read(logs.get, 1), Log)
    assert_type(await db.write(logs.insert, Log(id=999, text="x")), Log)
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        await db.read(db.execute, ADD_LOG, ["a read cannot change the file"])


async def test_a_read_and_the_loop_do_not_wait_for_a_change(db: Database):
    gate = Gate(db)
    task = await gate.run("slow")
    start = time.perf_counter()
    assert await db.read(texts, db) == []
    assert time.perf_counter() - start < 1
    gate.open.set()
    assert await task == "slow"
    assert await db.read(texts, db) == ["slow"]


async def test_a_change_cancelled_before_it_starts_never_runs(db: Database):
    gate = Gate(db)
    first = await gate.run("first")
    second = asyncio.create_task(db.write(db.execute, ADD_LOG, ["second"]))
    await asyncio.sleep(0.01)
    second.cancel()
    gate.open.set()
    await first
    with pytest.raises(asyncio.CancelledError):
        await second
    await db.write(db.execute, ADD_LOG, ["third"])
    assert texts(db) == ["first", "third"]


async def test_a_change_cancelled_while_it_runs_is_kept(db: Database):
    gate = Gate(db)
    task = await gate.run("running")
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    gate.open.set()
    await db.write(db.execute, ADD_LOG, ["next"])
    assert texts(db) == ["running", "next"]


# --- Added in the review ---


def test_insert_ignore_keeps_a_row_that_is_there(items: Table[Item]):
    assert items.insert_ignore(Item(id=3, name="bolt")) == Item(id=3, name="bolt")
    assert items.insert_ignore(Item(id=3, name="nut")) is None
    assert items.get(3).name == "bolt"


def test_without_foreign_keys_a_row_can_come_before_the_row_it_names(path):
    with Database(path, SCHEMA, foreign_keys=False) as copy:
        copy.table("part", Part, key=("item", "slot")).insert(Part(item=7, slot=1, label="head"))
        copy.table("item", Item).insert(Item(id=7, name="bolt"))
    with Database(path, SCHEMA) as db, pytest.raises(ConstraintError):
        db.table("part", Part, key=("item", "slot")).insert(Part(item=8, slot=1, label="head"))


async def test_a_closed_database_refuses_every_call(path):
    db = Database(path, SCHEMA)
    logs = db.table("log", Log)
    db.close()
    for call in (logs.count, lambda: db.execute(ADD_LOG, ["x"])):
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            call()
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        await db.read(logs.count)
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        await db.write(db.execute, ADD_LOG, ["x"])


async def test_a_block_is_refused_on_the_thread_of_an_event_loop(db: Database):
    with pytest.raises(RuntimeError, match="event loop"), db.transaction():
        pass
    with pytest.raises(RuntimeError, match="event loop"), db.snapshot():
        pass
    assert db.execute(ADD_LOG, ["one call is its own change"]) == 1
