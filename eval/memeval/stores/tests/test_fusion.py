"""FusionStore — cross-backend RRF fusion (Elastic Atlas style, rank constant 60)."""

from __future__ import annotations

from memeval.schema import MemoryItem, RetrievedItem
from memeval.stores.fusion import FusionStore
from memeval.stores.sqlite_store import SqliteVectorStore


def _item(item_id: str) -> MemoryItem:
    return MemoryItem(item_id=item_id, content=f"content of {item_id}", timestamp=1.0)


class _Fixed:
    """Search-only stub returning a preset ranked id list (deterministic RRF inputs)."""

    def __init__(self, ranked_ids: list[str]) -> None:
        self._ranked = ranked_ids

    def search(self, query, *, k=5, as_of=None, **kwargs):
        return [RetrievedItem(item=_item(i), score=1.0 - r * 0.1, rank=r)
                for r, i in enumerate(self._ranked[:k])]


def test_rrf_two_mid_ranks_beat_one_first_rank(tmp_path):
    # "both" is rank 2 in TWO backends: 2/(60+2) ≈ 0.0323 > "solo" rank 1 in one: 1/61 ≈ 0.0164
    inner = SqliteVectorStore(str(tmp_path / "m.db"))
    store = FusionStore(inner, {"a": _Fixed(["solo", "both"]), "b": _Fixed(["other", "both"])})
    hits = store.search("q", k=3)
    assert hits[0].item_id == "both"
    assert hits[0].score == 2 * (1.0 / 62)
    assert [h.rank for h in hits] == [0, 1, 2]


def test_dedup_by_item_id(tmp_path):
    inner = SqliteVectorStore(str(tmp_path / "m.db"))
    store = FusionStore(inner, {"a": _Fixed(["x", "y"]), "b": _Fixed(["x"])})
    hits = store.search("q", k=5)
    assert [h.item_id for h in hits].count("x") == 1
    assert len(hits) == 2


def test_delegation_and_k_zero(tmp_path):
    inner = SqliteVectorStore(str(tmp_path / "m.db"))
    inner.write(_item("a"))
    store = FusionStore(inner, {"vectors": inner})
    # write/get/all/delete delegate to the inner routed store
    store.write(_item("b"))
    assert store.get("b") is not None
    assert len(store.all()) == 2
    assert store.delete("b") is True
    # k<=0 short-circuits
    assert store.search("anything", k=0) == []
