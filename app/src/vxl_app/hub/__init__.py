"""Lab records and their rules. db.py assembles the tables. HTTP routes live in server.hub."""

from typing import Any

type SeedRow = tuple[str, tuple[str, ...], tuple[Any, ...]]
"""A built-in row of the Hub database, with its table, columns and values."""
