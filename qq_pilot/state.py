"""A process lease is held before opening the event journal."""
import sqlite3
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def exclusive_state(directory):
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    connection = sqlite3.connect(directory / "process-lock.sqlite3", timeout=0)
    try:
        connection.execute("BEGIN EXCLUSIVE")
        yield
    finally:
        connection.close()
