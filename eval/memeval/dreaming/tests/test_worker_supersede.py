"""Unit tests for supersession chains in the Job 2 contradiction pass (ADR-storage-015).

``MEMORY_SUPERSEDE`` default OFF => losers deleted byte-identically to today.
``MEMORY_SUPERSEDE=1`` => losers RETAINED as audit rows: loser metadata gains
``superseded_by`` / ``superseded_at``, winner gains ``supersedes_id``; the mutation-set
disjointness accounting is unchanged; superseded rows are inert to later dream runs.
The recall-side filter is covered in ``eval/memeval/stores/tests/test_supersede.py``.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

pytest.importorskip("detect_secrets")

from memeval.dreaming import worker as worker_module
from memeval.dreaming.llm import Completion
from memeval.dreaming.worker import DreamingWorker, _read_use_supersede
from memeval.harness import InMemoryStore
from memeval.schema import MemoryItem
from memeval.stores.supersede import SUPERSEDED_AT, SUPERSEDED_BY, SUPERSEDES_ID


# --------------------------------------------------------------------------- #
# Helpers + stubs (house style: standalone per test file)
# --------------------------------------------------------------------------- #

_FIXED_NOW: float = 1_700_000_000.0


def _ok_pairs_completion(pairs: list[dict], tokens_in: int = 100, tokens_out: int = 50) -> Completion:
    """Build a Completion containing a valid pairs JSON for stub clients."""
    return Completion(text=json.dumps({"pairs": pairs}), tokens_in=tokens_in, tokens_out=tokens_out)


class _StubClient:
    """Deterministic LLMClient — returns a single canned completion on each call."""

    model: str = "test-model"

    def __init__(self, completion: Completion | None = None):
        self._next = completion

    def complete(self, prompt: Any, *, system: Any = None, max_tokens: int = 1024) -> Completion:
        return self._next or Completion(text="", tokens_in=0, tokens_out=0)


class _DeleteAwareStore(InMemoryStore):
    """InMemoryStore subclass — adds idempotent ``delete()``."""

    def delete(self, item_id: str) -> bool:
        if item_id in self._items:
            del self._items[item_id]
            self._order = [i for i in self._order if i != item_id]
            return True
        return False


def _mk_item(
    item_id: str,
    content: str,
    *,
    timestamp: float = 1000.0,
    metadata: dict | None = None,
) -> MemoryItem:
    return MemoryItem(
        item_id=item_id,
        content=content,
        timestamp=timestamp,
        relevancy=1.0,
        session_id="s1",
        source="test",
        tags=[],
        embedding=None,
        tokens=0,
        version=1,
        metadata=dict(metadata or {}),
    )


def _store_with(*items: MemoryItem) -> _DeleteAwareStore:
    s = _DeleteAwareStore()
    for it in items:
        s.write(it)
    return s


def _set_stub(monkeypatch: pytest.MonkeyPatch, client: _StubClient) -> _StubClient:
    monkeypatch.setattr(worker_module, "_make_llm_client", lambda: client)
    return client


def _contr_fixture() -> tuple[_DeleteAwareStore, list[dict]]:
    """Two contradictory items + the stub pair pointing at them."""
    store = _store_with(
        _mk_item("contr-1", "earth is round", timestamp=_FIXED_NOW - 1 * 86400),
        _mk_item("contr-2", "earth is flat", timestamp=_FIXED_NOW - 2 * 86400),
    )
    pairs = [{"a_id": "contr-1", "b_id": "contr-2", "rationale": "earth shape"}]
    return store, pairs


def _pairwise_disjoint(*sets: set) -> bool:
    for i in range(len(sets)):
        for j in range(i + 1, len(sets)):
            if sets[i] & sets[j]:
                return False
    return True


# --------------------------------------------------------------------------- #
# Autouse fixtures — keep tests independent + offline (house pattern)
# --------------------------------------------------------------------------- #


@pytest.fixture(autouse=True)
def _disable_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DREAM_ITEM_RETENTION_DAYS", "0")


@pytest.fixture(autouse=True)
def _pin_v1_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the v1 shuffle-batch contradiction path (stub responses are v1-shaped)."""
    monkeypatch.setenv("DREAM_DEDUP_NEIGHBORHOOD", "0")
    monkeypatch.setenv("DREAM_CONTRADICTION_NEIGHBORHOOD", "0")


@pytest.fixture(autouse=True)
def _flag_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """Strip residual MEMORY_SUPERSEDE so each test states its own flag posture."""
    monkeypatch.delenv("MEMORY_SUPERSEDE", raising=False)


@pytest.fixture(autouse=True)
def _isolate_basedir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    base = tmp_path / "memory-store"
    base.mkdir()
    monkeypatch.setenv("MEMORY_STORE", str(base))
    return base


@pytest.fixture(autouse=True)
def _no_network_fs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("memeval.dreaming.worker._is_network_fs", lambda path: False)
    monkeypatch.setattr("memeval.dreaming._state._is_network_fs", lambda path: False)


@pytest.fixture(autouse=True)
def _stub_llm_client(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        worker_module,
        "_make_llm_client",
        lambda: _StubClient(Completion(text="", tokens_in=0, tokens_out=0)),
    )


@pytest.fixture(autouse=True)
def _fixed_now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker_module, "_now", lambda: _FIXED_NOW)


@pytest.fixture
def spy_emit(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    captured: list[tuple[str, dict[str, Any]]] = []

    def _fake(event_type: str, **fields: Any) -> None:
        captured.append((event_type, fields))

    monkeypatch.setattr("memeval.dreaming.worker.emit", _fake)
    monkeypatch.setattr("memeval.dreaming._state.emit", _fake)
    return captured


# --------------------------------------------------------------------------- #
# Flag parse
# --------------------------------------------------------------------------- #


def test_flag_default_off_and_off_spellings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MEMORY_SUPERSEDE", raising=False)
    assert _read_use_supersede() is False
    for off in ("", "0", "off", "false", "none", "OFF", "False"):
        monkeypatch.setenv("MEMORY_SUPERSEDE", off)
        assert _read_use_supersede() is False
    for on in ("1", "true", "on"):
        monkeypatch.setenv("MEMORY_SUPERSEDE", on)
        assert _read_use_supersede() is True


# --------------------------------------------------------------------------- #
# (a) Regression lock — flag OFF deletes losers exactly as before
# --------------------------------------------------------------------------- #


def test_flag_off_loser_deleted_exactly_as_before(
    monkeypatch: pytest.MonkeyPatch, spy_emit: list
) -> None:
    store, pairs = _contr_fixture()
    _set_stub(monkeypatch, _StubClient(_ok_pairs_completion(pairs)))
    spy = MagicMock(wraps=store.delete)
    store.delete = spy  # type: ignore[method-assign]
    result = DreamingWorker(store).run()
    assert len(result["contradicted"]["pairs"]) == 1
    loser_id = result["contradicted"]["pairs"][0]["loser_id"]
    winner_id = result["contradicted"]["pairs"][0]["winner_id"]
    # loser hard-deleted, exactly one delete call, targeting the loser
    assert store.get(loser_id) is None
    assert [c.args[0] for c in spy.call_args_list] == [loser_id]
    # winner untouched — no supersession vocabulary anywhere
    winner = store.get(winner_id)
    assert winner is not None
    assert SUPERSEDES_ID not in winner.metadata
    # no supersession event on the delete path
    assert not any(e[0] == "dream.supersede" for e in spy_emit)


# --------------------------------------------------------------------------- #
# (b) Flag ON — loser retained with markers, winner carries supersedes_id
# --------------------------------------------------------------------------- #


def test_flag_on_loser_retained_with_markers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEMORY_SUPERSEDE", "1")
    store, pairs = _contr_fixture()
    _set_stub(monkeypatch, _StubClient(_ok_pairs_completion(pairs)))
    spy = MagicMock(wraps=store.delete)
    store.delete = spy  # type: ignore[method-assign]
    result = DreamingWorker(store).run()
    assert len(result["contradicted"]["pairs"]) == 1
    loser_id = result["contradicted"]["pairs"][0]["loser_id"]
    winner_id = result["contradicted"]["pairs"][0]["winner_id"]
    # loser retained in the raw store, marked
    loser = store.get(loser_id)
    assert loser is not None
    assert loser.metadata[SUPERSEDED_BY] == winner_id
    assert loser.metadata[SUPERSEDED_AT] == _FIXED_NOW
    # winner carries the forward pointer
    winner = store.get(winner_id)
    assert winner is not None
    assert winner.metadata[SUPERSEDES_ID] == loser_id
    # NO delete fired for the contradiction loser
    assert spy.call_count == 0
    # summary accounting unchanged: the pair still counts as contradicted
    assert result["counts"]["items_contradicted"] == 1


def test_flag_on_emits_dream_supersede_event(
    monkeypatch: pytest.MonkeyPatch, spy_emit: list
) -> None:
    monkeypatch.setenv("MEMORY_SUPERSEDE", "1")
    store, pairs = _contr_fixture()
    _set_stub(monkeypatch, _StubClient(_ok_pairs_completion(pairs)))
    result = DreamingWorker(store).run()
    loser_id = result["contradicted"]["pairs"][0]["loser_id"]
    winner_id = result["contradicted"]["pairs"][0]["winner_id"]
    events = [e for e in spy_emit if e[0] == "dream.supersede"]
    assert len(events) == 1
    kw = events[0][1]
    assert kw["loser_id"] == loser_id
    assert kw["winner_id"] == winner_id
    assert kw["superseded_at"] == _FIXED_NOW


# --------------------------------------------------------------------------- #
# (e) Disjointness accounting still passes with the flag on
# --------------------------------------------------------------------------- #


def test_flag_on_disjointness_accounting_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEMORY_SUPERSEDE", "1")
    monkeypatch.setenv("DREAM_ITEM_RETENTION_DAYS", "30")
    items = [
        _mk_item("stale", "stale", timestamp=_FIXED_NOW - 60 * 86400),
        _mk_item("dup-a", "duplicate", timestamp=_FIXED_NOW - 1 * 86400),
        _mk_item("dup-b", "Duplicate!", timestamp=_FIXED_NOW - 2 * 86400),
        _mk_item("contr-1", "earth is round", timestamp=_FIXED_NOW - 1 * 86400),
        _mk_item("contr-2", "earth is flat", timestamp=_FIXED_NOW - 2 * 86400),
    ]
    store = _store_with(*items)
    _set_stub(monkeypatch, _StubClient(_ok_pairs_completion(
        [{"a_id": "contr-1", "b_id": "contr-2", "rationale": "earth shape"}]
    )))
    result = DreamingWorker(store).run()  # would raise RuntimeError on overlap
    pruned = set(result["pruned"]["item_ids"])
    retired = {iid for c in result["clusters"] for iid in c["retired_ids"]}
    contradicted = {p["loser_id"] for p in result["contradicted"]["pairs"]}
    winners = {p["winner_id"] for p in result["contradicted"]["pairs"]} | {
        c["winner_id"] for c in result["clusters"]
    }
    assert contradicted, "fixture failed to fire the contradiction pass"
    assert _pairwise_disjoint(pruned, retired, contradicted, winners)
    # superseded loser is retained even though it sits in the contradicted set
    assert store.get(next(iter(contradicted))) is not None


# --------------------------------------------------------------------------- #
# Superseded audit rows are inert to consolidation (any flag posture)
# --------------------------------------------------------------------------- #


def test_superseded_rows_inert_to_next_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEMORY_SUPERSEDE", "1")
    store, pairs = _contr_fixture()
    _set_stub(monkeypatch, _StubClient(_ok_pairs_completion(pairs)))
    first = DreamingWorker(store).run()
    loser_id = first["contradicted"]["pairs"][0]["loser_id"]
    marked = store.get(loser_id)
    assert marked is not None
    # Second run, same stub still claiming the same pair: the retained loser is
    # OUT of the working set, so the pair's loser id is invalid for the batch
    # and no mutation may touch the audit row.
    second = DreamingWorker(store).run()
    assert second["counts"]["total_items"] == 1  # only the live winner examined
    assert second["contradicted"]["pairs"] == []
    survivor = store.get(loser_id)
    assert survivor is not None
    assert survivor.metadata[SUPERSEDED_BY] == marked.metadata[SUPERSEDED_BY]
    assert survivor.metadata[SUPERSEDED_AT] == marked.metadata[SUPERSEDED_AT]


def test_preexisting_superseded_row_never_pruned_even_flag_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MEMORY_SUPERSEDE", raising=False)
    monkeypatch.setenv("DREAM_ITEM_RETENTION_DAYS", "30")
    # Stale enough that TTL would prune it if it entered the working set.
    audit_row = _mk_item(
        "old-superseded",
        "obsolete fact",
        timestamp=_FIXED_NOW - 365 * 86400,
        metadata={SUPERSEDED_BY: "some-winner", SUPERSEDED_AT: _FIXED_NOW - 100.0},
    )
    live = _mk_item("live", "current fact", timestamp=_FIXED_NOW - 1 * 86400)
    store = _store_with(audit_row, live)
    result = DreamingWorker(store).run()
    assert result["counts"]["total_items"] == 1  # audit row excluded from the walk
    assert "old-superseded" not in result["pruned"]["item_ids"]
    assert store.get("old-superseded") is not None
