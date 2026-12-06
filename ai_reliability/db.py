"""SQLite connections that close when used as context managers."""

import sqlite3
from pathlib import Path
from typing import Any


class ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type: Any, exc_value: Any, traceback: Any) -> bool:
        try:
            return bool(super().__exit__(exc_type, exc_value, traceback))
        finally:
            self.close()


def connect(path: Path | str, **kwargs: Any) -> ClosingConnection:
    return sqlite3.connect(path, factory=ClosingConnection, **kwargs)
