"""SQLite storage for people, face embeddings, remembered facts, and visits."""

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Self

import numpy as np
import numpy.typing as npt

DB_FILENAME = "pgf.db"
MAX_NAME_LENGTH = 50
MAX_FACT_LENGTH = 200

Status = Literal["active", "pending"]

MIGRATIONS: tuple[str, ...] = (
    """
    CREATE TABLE people (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'pending')),
        greeting TEXT,
        cooldown_seconds INTEGER CHECK (cooldown_seconds >= 0),
        created_at TEXT NOT NULL
    ) STRICT;

    CREATE TABLE face_embeddings (
        id INTEGER PRIMARY KEY,
        person_id INTEGER NOT NULL REFERENCES people (id) ON DELETE CASCADE,
        model TEXT NOT NULL,
        vector BLOB NOT NULL,
        created_at TEXT NOT NULL
    ) STRICT;
    CREATE INDEX face_embeddings_model ON face_embeddings (model, person_id);

    CREATE TABLE facts (
        id INTEGER PRIMARY KEY,
        person_id INTEGER NOT NULL REFERENCES people (id) ON DELETE CASCADE,
        text TEXT NOT NULL,
        created_at TEXT NOT NULL
    ) STRICT;
    CREATE UNIQUE INDEX facts_unique ON facts (person_id, text COLLATE NOCASE);

    CREATE TABLE visits (
        id INTEGER PRIMARY KEY,
        person_id INTEGER NOT NULL REFERENCES people (id) ON DELETE CASCADE,
        seen_at TEXT NOT NULL,
        greeted INTEGER NOT NULL CHECK (greeted IN (0, 1))
    ) STRICT;
    CREATE INDEX visits_person_seen ON visits (person_id, seen_at);
    """,
    """
    ALTER TABLE people ADD COLUMN owner INTEGER NOT NULL DEFAULT 0 CHECK (owner IN (0, 1));
    CREATE UNIQUE INDEX people_one_owner ON people (owner) WHERE owner = 1;
    """,
)


class StoreError(Exception):
    pass


class DuplicateNameError(StoreError):
    pass


class UnknownPersonError(StoreError):
    pass


@dataclass(frozen=True)
class Person:
    id: int
    name: str
    status: Status
    greeting: str | None
    cooldown_seconds: int | None
    created_at: datetime
    owner: bool = False
    """Whose office this is. Only their recognized face unlocks their private connectors."""


@dataclass(frozen=True)
class Fact:
    id: int
    person_id: int
    text: str
    created_at: datetime


@dataclass(frozen=True)
class Visit:
    person_id: int
    seen_at: datetime
    greeted: bool


@dataclass(frozen=True)
class Embeddings:
    """All stored vectors for one model: row i of `vectors` belongs to `person_ids[i]`."""

    person_ids: tuple[int, ...]
    vectors: npt.NDArray[np.float32]


def _now() -> datetime:
    return datetime.now(UTC)


def _to_text(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise ValueError("datetimes must be timezone-aware")
    return moment.astimezone(UTC).isoformat()


def _from_text(value: str) -> datetime:
    return datetime.fromisoformat(value)


def clean_name(name: str) -> str:
    cleaned = " ".join(name.split())
    if not cleaned:
        raise ValueError("name must not be empty")
    if len(cleaned) > MAX_NAME_LENGTH:
        raise ValueError(f"name must be at most {MAX_NAME_LENGTH} characters")
    return cleaned


def _person(row: sqlite3.Row) -> Person:
    return Person(
        id=row["id"],
        name=row["name"],
        status=row["status"],
        greeting=row["greeting"],
        cooldown_seconds=row["cooldown_seconds"],
        created_at=_from_text(row["created_at"]),
        owner=bool(row["owner"]),
    )


class Store:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._db = connection
        self._lock = threading.Lock()

    @classmethod
    def open(cls, path: Path) -> Self:
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(path, check_same_thread=False, autocommit=True)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        store = cls(connection)
        store._migrate()
        return store

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def _migrate(self) -> None:
        with self._transaction() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > len(MIGRATIONS):
                raise StoreError(f"database schema v{version} is newer than this code")
            for number, script in enumerate(MIGRATIONS[version:], start=version + 1):
                for statement in filter(str.strip, script.split(";")):
                    db.execute(statement)
                db.execute(f"PRAGMA user_version = {number}")

    def schema_version(self) -> int:
        with self._lock:
            return self._db.execute("PRAGMA user_version").fetchone()[0]

    def add_person(
        self, name: str, status: Status = "active", *, at: datetime | None = None
    ) -> Person:
        name = clean_name(name)
        try:
            with self._transaction() as db:
                cursor = db.execute(
                    "INSERT INTO people (name, status, created_at) VALUES (?, ?, ?)",
                    (name, status, _to_text(at or _now())),
                )
        except sqlite3.IntegrityError as exc:
            raise DuplicateNameError(f"someone named {name!r} already exists") from exc
        assert cursor.lastrowid is not None
        return self.get_person(cursor.lastrowid)

    def get_person(self, person_id: int) -> Person:
        with self._lock:
            row = self._db.execute("SELECT * FROM people WHERE id = ?", (person_id,)).fetchone()
        if row is None:
            raise UnknownPersonError(f"no person with id {person_id}")
        return _person(row)

    def find_person(self, name: str) -> Person | None:
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM people WHERE name = ?", (" ".join(name.split()),)
            ).fetchone()
        return _person(row) if row else None

    def list_people(self, status: Status | None = None) -> list[Person]:
        query = "SELECT * FROM people"
        params: tuple[str, ...] = ()
        if status:
            query += " WHERE status = ?"
            params = (status,)
        with self._lock:
            rows = self._db.execute(query + " ORDER BY name", params).fetchall()
        return [_person(row) for row in rows]

    def update_person(
        self,
        person_id: int,
        *,
        name: str | None = None,
        status: Status | None = None,
        greeting: str | None = None,
        cooldown_seconds: int | None = None,
        clear_greeting: bool = False,
        clear_cooldown: bool = False,
    ) -> Person:
        changes: dict[str, object] = {}
        if name is not None:
            changes["name"] = clean_name(name)
        if status is not None:
            changes["status"] = status
        if clear_greeting:
            changes["greeting"] = None
        elif greeting is not None:
            changes["greeting"] = " ".join(greeting.split()) or None
        if clear_cooldown:
            changes["cooldown_seconds"] = None
        elif cooldown_seconds is not None:
            changes["cooldown_seconds"] = cooldown_seconds
        if changes:
            assignments = ", ".join(f"{column} = ?" for column in changes)
            try:
                with self._transaction() as db:
                    cursor = db.execute(
                        f"UPDATE people SET {assignments} WHERE id = ?",
                        (*changes.values(), person_id),
                    )
            except sqlite3.IntegrityError as exc:
                raise DuplicateNameError(f"someone named {changes.get('name')!r} exists") from exc
            if cursor.rowcount == 0:
                raise UnknownPersonError(f"no person with id {person_id}")
        return self.get_person(person_id)

    def owner(self) -> Person | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM people WHERE owner = 1").fetchone()
        return _person(row) if row else None

    def set_owner(self, person_id: int | None) -> Person | None:
        """Makes this person the owner, or nobody when None; there is only ever one."""
        if person_id is not None:
            self.get_person(person_id)
        with self._transaction() as db:
            db.execute("UPDATE people SET owner = 0 WHERE owner = 1")
            if person_id is not None:
                db.execute(
                    "UPDATE people SET owner = 1, status = 'active' WHERE id = ?", (person_id,)
                )
        return self.owner()

    def delete_person(self, person_id: int) -> None:
        with self._transaction() as db:
            cursor = db.execute("DELETE FROM people WHERE id = ?", (person_id,))
        if cursor.rowcount == 0:
            raise UnknownPersonError(f"no person with id {person_id}")

    def add_embedding(
        self,
        person_id: int,
        model: str,
        vector: npt.ArrayLike,
        *,
        at: datetime | None = None,
    ) -> None:
        array = np.asarray(vector, dtype=np.float32)
        if array.ndim != 1 or array.size == 0 or not np.all(np.isfinite(array)):
            raise ValueError("embedding must be a non-empty 1-D array of finite numbers")
        self.get_person(person_id)
        with self._transaction() as db:
            existing = db.execute(
                "SELECT length(vector) FROM face_embeddings WHERE model = ? LIMIT 1", (model,)
            ).fetchone()
            if existing and existing[0] != array.nbytes:
                raise ValueError(
                    f"{model} embeddings have {existing[0] // 4} dimensions, got {array.size}"
                )
            db.execute(
                "INSERT INTO face_embeddings (person_id, model, vector, created_at)"
                " VALUES (?, ?, ?, ?)",
                (person_id, model, array.tobytes(), _to_text(at or _now())),
            )

    def load_embeddings(self, model: str, status: Status = "active") -> Embeddings:
        with self._lock:
            rows = self._db.execute(
                "SELECT e.person_id, e.vector FROM face_embeddings e"
                " JOIN people p ON p.id = e.person_id"
                " WHERE e.model = ? AND p.status = ? ORDER BY e.id",
                (model, status),
            ).fetchall()
        if not rows:
            return Embeddings((), np.empty((0, 0), dtype=np.float32))
        vectors = np.stack([np.frombuffer(row["vector"], dtype=np.float32) for row in rows])
        return Embeddings(tuple(row["person_id"] for row in rows), vectors)

    def count_embeddings(self, person_id: int, model: str) -> int:
        with self._lock:
            return self._db.execute(
                "SELECT count(*) FROM face_embeddings WHERE person_id = ? AND model = ?",
                (person_id, model),
            ).fetchone()[0]

    def delete_embeddings(self, person_id: int, model: str | None = None) -> None:
        query = "DELETE FROM face_embeddings WHERE person_id = ?"
        params: tuple[object, ...] = (person_id,)
        if model is not None:
            query += " AND model = ?"
            params = (person_id, model)
        with self._transaction() as db:
            db.execute(query, params)

    def add_fact(self, person_id: int, text: str, *, at: datetime | None = None) -> bool:
        """Remember a fact; returns False if it is empty, too long, or already known."""
        text = " ".join(text.split())
        if not text or len(text) > MAX_FACT_LENGTH:
            return False
        self.get_person(person_id)
        with self._transaction() as db:
            cursor = db.execute(
                "INSERT OR IGNORE INTO facts (person_id, text, created_at) VALUES (?, ?, ?)",
                (person_id, text, _to_text(at or _now())),
            )
        return cursor.rowcount == 1

    def list_facts(self, person_id: int, limit: int | None = None) -> list[Fact]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM facts WHERE person_id = ? ORDER BY created_at DESC, id DESC LIMIT ?",
                (person_id, -1 if limit is None else limit),
            ).fetchall()
        return [
            Fact(row["id"], row["person_id"], row["text"], _from_text(row["created_at"]))
            for row in rows
        ]

    def delete_fact(self, fact_id: int) -> None:
        with self._transaction() as db:
            db.execute("DELETE FROM facts WHERE id = ?", (fact_id,))

    def record_visit(self, person_id: int, *, greeted: bool, at: datetime | None = None) -> Visit:
        visit = Visit(person_id, at or _now(), greeted)
        self.get_person(person_id)
        with self._transaction() as db:
            db.execute(
                "INSERT INTO visits (person_id, seen_at, greeted) VALUES (?, ?, ?)",
                (person_id, _to_text(visit.seen_at), int(greeted)),
            )
        return visit

    def last_visit(self, person_id: int, *, greeted_only: bool = False) -> Visit | None:
        query = "SELECT * FROM visits WHERE person_id = ?"
        if greeted_only:
            query += " AND greeted = 1"
        with self._lock:
            row = self._db.execute(
                query + " ORDER BY seen_at DESC, id DESC LIMIT 1", (person_id,)
            ).fetchone()
        if row is None:
            return None
        return Visit(row["person_id"], _from_text(row["seen_at"]), bool(row["greeted"]))

    def recent_visits(self, limit: int = 50) -> list[Visit]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM visits ORDER BY seen_at DESC, id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [Visit(r["person_id"], _from_text(r["seen_at"]), bool(r["greeted"])) for r in rows]
