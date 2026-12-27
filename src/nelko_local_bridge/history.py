"""Private local history of exact label bitmaps that were sent to the printer."""

from contextlib import contextmanager
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import uuid

PAPER_KEYS = ("width_mm", "length_mm", "gap_mm", "density", "copies")


class HistoryNotFound(ValueError):
    pass


class HistoryStore:
    def __init__(self, path):
        self.path = Path(path)

    @contextmanager
    def connection(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        connection = sqlite3.connect(self.path, timeout=3)
        try:
            os.chmod(self.path, 0o600)
            connection.execute("PRAGMA secure_delete = ON")
            connection.execute("""CREATE TABLE IF NOT EXISTS print_history (
                id TEXT PRIMARY KEY, sent_at TEXT NOT NULL, title TEXT NOT NULL,
                kind TEXT NOT NULL, settings TEXT NOT NULL, image BLOB NOT NULL)""")
            connection.execute("CREATE INDEX IF NOT EXISTS history_date ON print_history(sent_at DESC, id DESC)")
            connection.row_factory = sqlite3.Row
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def metadata(row):
        return {key: row[key] for key in ("id", "sent_at", "title", "kind")} | json.loads(row["settings"])

    def add(self, label, image, title, kind):
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        identifier = uuid.uuid4().hex
        sent_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        settings = {key: label[key] for key in PAPER_KEYS}
        with self.connection() as connection:
            connection.execute("INSERT INTO print_history VALUES (?, ?, ?, ?, ?, ?)",
                               (identifier, sent_at, title, kind, json.dumps(settings), buffer.getvalue()))
        return identifier

    def list(self, limit=12, offset=0):
        with self.connection() as connection:
            rows = connection.execute("SELECT id, sent_at, title, kind, settings FROM print_history "
                                      "ORDER BY sent_at DESC, id DESC LIMIT ? OFFSET ?", (limit + 1, offset)).fetchall()
        return {"entries": [self.metadata(row) for row in rows[:limit]], "has_more": len(rows) > limit}

    def get(self, identifier):
        if not isinstance(identifier, str) or not re.fullmatch(r"[a-f0-9]{32}", identifier):
            raise HistoryNotFound("Saved label not found.")
        with self.connection() as connection:
            row = connection.execute("SELECT * FROM print_history WHERE id = ?", (identifier,)).fetchone()
        if row is None:
            raise HistoryNotFound("Saved label not found.")
        return self.metadata(row) | {"image": bytes(row["image"])}

    def delete(self, identifier):
        self.get(identifier)
        with self.connection() as connection:
            connection.execute("DELETE FROM print_history WHERE id = ?", (identifier,))

    def clear(self):
        with self.connection() as connection:
            return connection.execute("DELETE FROM print_history").rowcount
