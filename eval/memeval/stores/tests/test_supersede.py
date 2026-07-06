"""SupersedeFilterStore — supersession-chain recall filter (ADR-storage-015)."""

from __future__ import annotations

from memeval.schema import MemoryItem
from memeval.stores.sqlite_store import SqliteVectorStore
from memeval.stores.supersede import (
    SUPERSEDED_AT,
    SUPERSEDED_BY,
    SUPERSEDES_ID,
    SupersedeFilterStore,
    is_superseded,
)


def _mk(item_id: str, content: str, metadata: dict | None = None) -> MemoryItem:
    return MemoryItem(item_id=item_id, content=content, timestamp=1.0,
                      metadata=dict(metadata or {}))


def _seeded(tmp_path, *items: MemoryItem) -> SqliteVectorStore:
    inner = SqliteVectorStore(str(tmp_path / "m.db"))
    for it in items:
        inner.write(it)
    return inner


def test_is_superseded_predicate():
    assert is_superseded(None) is False
    assert is_superseded(_mk("a", "x")) is False
    assert is_superseded(_mk("a", "x", {SUPERSEDED_BY: "w", SUPERSEDED_AT: 5.0})) is True
    # winner-side marker alone does NOT make an item superseded
    assert is_superseded(_mk("w", "x", {SUPERSEDES_ID: "a"})) is False


def test_search_never_returns_a_superseded_item(tmp_path):
    inner = _seeded(
        tmp_path,
        _mk("loser", "the parser handles unicode text", {SUPERSEDED_BY: "winner", SUPERSEDED_AT: 5.0}),
        _mk("winner", "the parser handles unicode text correctly", {SUPERSEDES_ID: "loser"}),
    )
    store = SupersedeFilterStore(inner)
    hits = store.search("parser unicode", k=5)
    ids = [h.item_id for h in hits]
    assert "loser" not in ids
    assert "winner" in ids


def test_search_backfills_to_k_when_superseded_crowds_topk(tmp_path):
    # Superseded row is the strongest lexical match; a live row exists deeper.
    inner = _seeded(
        tmp_path,
        _mk("loser", "parser unicode parser unicode", {SUPERSEDED_BY: "winner", SUPERSEDED_AT: 5.0}),
        _mk("live", "parser notes", {}),
    )
    store = SupersedeFilterStore(inner)
    hits = store.search("parser unicode", k=1)
    assert [h.item_id for h in hits] == ["live"]
    assert hits[0].rank == 0  # rank re-numbered after the drop


def test_search_byte_identical_when_nothing_superseded(tmp_path):
    inner = _seeded(
        tmp_path,
        _mk("a", "pin dependency versions"),
        _mk("b", "pin the python version in ci"),
    )
    store = SupersedeFilterStore(inner)
    raw = inner.search("pin version", k=2)
    wrapped = store.search("pin version", k=2)
    assert [(h.item_id, h.rank, h.score) for h in wrapped] == [
        (h.item_id, h.rank, h.score) for h in raw
    ]


def test_include_superseded_escape_hatch_returns_audit_row(tmp_path):
    inner = _seeded(
        tmp_path,
        _mk("loser", "parser unicode handling", {SUPERSEDED_BY: "winner", SUPERSEDED_AT: 5.0}),
    )
    store = SupersedeFilterStore(inner)
    assert store.search("parser unicode", k=5) == []
    audit = store.search("parser unicode", k=5, include_superseded=True)
    assert [h.item_id for h in audit] == ["loser"]


def test_get_all_write_delete_delegate_raw(tmp_path):
    # get/all stay RAW: audit tooling must always reach retained rows by id/scan.
    inner = _seeded(
        tmp_path,
        _mk("loser", "old fact", {SUPERSEDED_BY: "w", SUPERSEDED_AT: 5.0}),
    )
    store = SupersedeFilterStore(inner)
    assert store.get("loser") is not None
    assert [it.item_id for it in store.all()] == ["loser"]
    store.write(_mk("b", "new fact"))
    assert store.get("b") is not None
    assert store.delete("b") is True
