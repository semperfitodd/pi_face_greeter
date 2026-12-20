import sqlite3
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from pi_face_greeter.store import (
    MIGRATIONS,
    DuplicateNameError,
    Store,
    StoreError,
    UnknownPersonError,
)

MODEL = "sface"
T0 = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "nested" / "pgf.db"


@pytest.fixture
def store(db_path: Path) -> Iterator[Store]:
    with Store.open(db_path) as opened:
        yield opened


def test_open_creates_schema_and_pragmas(store: Store, db_path: Path) -> None:
    assert db_path.exists()
    assert store.schema_version() == len(MIGRATIONS)
    raw = sqlite3.connect(db_path)
    assert raw.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    raw.close()


def test_reopen_keeps_data(db_path: Path) -> None:
    with Store.open(db_path) as first:
        first.add_person("Todd")
    with Store.open(db_path) as second:
        assert [p.name for p in second.list_people()] == ["Todd"]


def test_newer_schema_is_rejected(db_path: Path) -> None:
    Store.open(db_path).close()
    raw = sqlite3.connect(db_path)
    raw.execute(f"PRAGMA user_version = {len(MIGRATIONS) + 1}")
    raw.close()
    with pytest.raises(StoreError, match="newer than this code"):
        Store.open(db_path)


def test_add_and_find_person(store: Store) -> None:
    person = store.add_person("  Todd   Smith ", at=T0)
    assert person.name == "Todd Smith"
    assert person.status == "active"
    assert person.created_at == T0
    assert store.find_person("todd smith") == person
    assert store.find_person("Nobody") is None


@pytest.mark.parametrize("name", ["", "   ", "x" * 51])
def test_invalid_names(store: Store, name: str) -> None:
    with pytest.raises(ValueError):
        store.add_person(name)


def test_duplicate_name_is_case_insensitive(store: Store) -> None:
    store.add_person("Todd")
    with pytest.raises(DuplicateNameError):
        store.add_person("TODD")


def test_list_people_sorted_and_filtered(store: Store) -> None:
    store.add_person("Zoe")
    store.add_person("Ann")
    store.add_person("Guest", status="pending")
    assert [p.name for p in store.list_people()] == ["Ann", "Guest", "Zoe"]
    assert [p.name for p in store.list_people("pending")] == ["Guest"]


def test_update_person(store: Store) -> None:
    person = store.add_person("Guest", status="pending")
    updated = store.update_person(
        person.id, name="Sam", status="active", greeting=" Hey  Sam! ", cooldown_seconds=60
    )
    assert (updated.name, updated.status, updated.greeting, updated.cooldown_seconds) == (
        "Sam",
        "active",
        "Hey Sam!",
        60,
    )
    cleared = store.update_person(person.id, clear_greeting=True, clear_cooldown=True)
    assert cleared.greeting is None
    assert cleared.cooldown_seconds is None


def test_update_person_errors(store: Store) -> None:
    store.add_person("Ann")
    sam = store.add_person("Sam")
    with pytest.raises(DuplicateNameError):
        store.update_person(sam.id, name="ann")
    with pytest.raises(UnknownPersonError):
        store.update_person(999, name="Nobody")


def test_delete_person_cascades(store: Store) -> None:
    person = store.add_person("Todd")
    store.add_embedding(person.id, MODEL, [1.0, 0.0])
    store.add_fact(person.id, "Likes hockey")
    store.record_visit(person.id, greeted=True)
    store.delete_person(person.id)
    assert store.load_embeddings(MODEL).person_ids == ()
    assert store.recent_visits() == []
    assert store.list_facts(person.id) == []
    with pytest.raises(UnknownPersonError):
        store.get_person(person.id)
    with pytest.raises(UnknownPersonError):
        store.delete_person(person.id)


def test_embeddings_round_trip(store: Store) -> None:
    todd = store.add_person("Todd")
    sam = store.add_person("Sam")
    store.add_embedding(todd.id, MODEL, [0.1, 0.2, 0.3])
    store.add_embedding(sam.id, MODEL, np.array([0.4, 0.5, 0.6]))
    store.add_embedding(todd.id, "other-model", [1.0])
    loaded = store.load_embeddings(MODEL)
    assert loaded.person_ids == (todd.id, sam.id)
    assert loaded.vectors.dtype == np.float32
    np.testing.assert_allclose(loaded.vectors, [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]], rtol=1e-6)
    assert store.count_embeddings(todd.id, MODEL) == 1


def test_embeddings_exclude_pending_by_default(store: Store) -> None:
    guest = store.add_person("Guest", status="pending")
    store.add_embedding(guest.id, MODEL, [1.0, 2.0])
    assert store.load_embeddings(MODEL).person_ids == ()
    assert store.load_embeddings(MODEL, status="pending").person_ids == (guest.id,)


def test_empty_embeddings_shape(store: Store) -> None:
    assert store.load_embeddings(MODEL).vectors.shape == (0, 0)


@pytest.mark.parametrize("vector", [[], [[1.0, 2.0]], [1.0, float("nan")]])
def test_invalid_embeddings(store: Store, vector: list[object]) -> None:
    person = store.add_person("Todd")
    with pytest.raises(ValueError):
        store.add_embedding(person.id, MODEL, vector)


def test_embedding_dimension_must_match_model(store: Store) -> None:
    person = store.add_person("Todd")
    store.add_embedding(person.id, MODEL, [1.0, 2.0])
    with pytest.raises(ValueError, match="2 dimensions, got 3"):
        store.add_embedding(person.id, MODEL, [1.0, 2.0, 3.0])


def test_embedding_for_unknown_person(store: Store) -> None:
    with pytest.raises(UnknownPersonError):
        store.add_embedding(42, MODEL, [1.0])


def test_delete_embeddings_by_model(store: Store) -> None:
    person = store.add_person("Todd")
    store.add_embedding(person.id, MODEL, [1.0])
    store.add_embedding(person.id, "hailo", [1.0, 2.0])
    store.delete_embeddings(person.id, MODEL)
    assert store.count_embeddings(person.id, MODEL) == 0
    assert store.count_embeddings(person.id, "hailo") == 1
    store.delete_embeddings(person.id)
    assert store.count_embeddings(person.id, "hailo") == 0


def test_facts(store: Store) -> None:
    person = store.add_person("Todd")
    assert store.add_fact(person.id, "Likes  hockey", at=T0)
    assert not store.add_fact(person.id, "likes hockey")
    assert not store.add_fact(person.id, "   ")
    assert not store.add_fact(person.id, "x" * 201)
    assert store.add_fact(person.id, "Works in cloud consulting", at=T0 + timedelta(hours=1))
    facts = store.list_facts(person.id)
    assert [f.text for f in facts] == ["Works in cloud consulting", "Likes hockey"]
    assert [f.text for f in store.list_facts(person.id, limit=1)] == ["Works in cloud consulting"]
    store.delete_fact(facts[0].id)
    assert [f.text for f in store.list_facts(person.id)] == ["Likes hockey"]


def test_fact_for_unknown_person(store: Store) -> None:
    with pytest.raises(UnknownPersonError):
        store.add_fact(42, "Something")


def test_visits(store: Store) -> None:
    todd = store.add_person("Todd")
    sam = store.add_person("Sam")
    assert store.last_visit(todd.id) is None
    store.record_visit(todd.id, greeted=True, at=T0)
    store.record_visit(todd.id, greeted=False, at=T0 + timedelta(minutes=5))
    store.record_visit(sam.id, greeted=True, at=T0 + timedelta(minutes=10))
    last = store.last_visit(todd.id)
    assert last is not None
    assert (last.seen_at, last.greeted) == (T0 + timedelta(minutes=5), False)
    greeted = store.last_visit(todd.id, greeted_only=True)
    assert greeted is not None
    assert greeted.seen_at == T0
    assert [v.person_id for v in store.recent_visits(limit=2)] == [sam.id, todd.id]


def test_naive_datetimes_rejected(store: Store) -> None:
    person = store.add_person("Todd")
    with pytest.raises(ValueError, match="timezone-aware"):
        store.record_visit(person.id, greeted=True, at=datetime(2026, 1, 1))


def test_failed_transaction_rolls_back(store: Store) -> None:
    store.add_person("Todd")
    with pytest.raises(DuplicateNameError):
        store.add_person("todd")
    assert store.add_person("Sam").name == "Sam"
    assert len(store.list_people()) == 2


def test_concurrent_writers(store: Store) -> None:
    person = store.add_person("Todd")

    def write(n: int) -> None:
        for i in range(20):
            store.add_fact(person.id, f"fact {n}-{i}")

    threads = [threading.Thread(target=write, args=(n,)) for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(store.list_facts(person.id)) == 80


def test_there_is_only_ever_one_owner(store: Store) -> None:
    todd, ava = store.add_person("Todd", status="pending"), store.add_person("Ava")
    assert store.owner() is None
    owner = store.set_owner(todd.id)
    assert owner and owner.name == "Todd" and owner.owner and owner.status == "active"
    store.set_owner(ava.id)
    assert store.owner() == store.get_person(ava.id) and not store.get_person(todd.id).owner
    assert store.set_owner(None) is None and store.owner() is None
