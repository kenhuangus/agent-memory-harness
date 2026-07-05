"""Provenance capsule on distilled lessons (ADR-dreaming-030).

$DREAM_PROVENANCE default OFF ⇒ extraction writes are byte-identical to
pre-030 (no provenance key in metadata). Truthy ("1", "strict") ⇒ every
extracted MemoryItem carries a CODE-SIDE capsule
``{attributed_to, excerpt, extracted_at, model}`` — the sha256-pinned
extraction prompt is untouched. ``strict`` additionally quarantines
provenance-less daydream lessons out of the consolidation pass; any other
value quarantines nothing (explicit grandfathering of pre-030 items).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from memeval.dreaming import worker as worker_module
from memeval.dreaming._extract import (
    _PROVENANCE_EXCERPT_MAX_LEN,
    extract_memories,
)
from memeval.dreaming.llm import Completion
from memeval.dreaming.redaction import redact
from memeval.dreaming.worker import DreamingWorker
from memeval.harness import InMemoryStore
from memeval.schema import MemoryItem

_VALID = (
    '{"memories":[{"content":"Pin the judge model before benchmarking.",'
    '"type":"Strategy"}],"rejected":[]}'
)


class _StubClient:
    model = "stub"

    def __init__(self, texts):
        self._texts = list(texts)
        self.calls = 0

    def complete(self, prompt, *, system, max_tokens):
        text = self._texts[min(self.calls, len(self._texts) - 1)]
        self.calls += 1
        return Completion(text=text, tokens_in=1, tokens_out=1)


def _idg():
    _idg.n += 1
    return f"m-{_idg.n}"


_idg.n = 0


def _extract(client, chunk="a coding transcript"):
    return extract_memories(
        redact(chunk), client=client,
        session_id="s", now=1.0, id_gen=_idg, max_tokens=64,
    )


# --------------------------------------------------------------------------- #
# §A — extraction-side capsule attach
# --------------------------------------------------------------------------- #
def test_flag_off_items_byte_identical_no_provenance_key(monkeypatch):
    monkeypatch.delenv("DREAM_PROVENANCE", raising=False)
    items = _extract(_StubClient([_VALID]))
    assert items is not None and len(items) == 1
    # Exact metadata surface pre-030 — no provenance key, nothing extra.
    assert items[0].metadata == {"extracted_from": "s", "okf_type": "Strategy"}


def test_flag_on_attaches_capsule(monkeypatch):
    monkeypatch.setenv("DREAM_PROVENANCE", "1")
    chunk = "lesson source transcript " * 40  # > 500 chars pre-redaction
    redacted = str(redact(chunk))
    items = _extract(_StubClient([_VALID]), chunk=chunk)
    assert items is not None and len(items) == 1
    cap = items[0].metadata["provenance"]
    assert cap["attributed_to"] == "s"
    assert cap["excerpt"] in redacted            # verbatim substring
    assert len(cap["excerpt"]) <= _PROVENANCE_EXCERPT_MAX_LEN
    assert cap["extracted_at"] == 1.0
    assert cap["model"] == "stub"
    # Pre-existing metadata keys are preserved alongside the capsule.
    assert items[0].metadata["extracted_from"] == "s"
    assert items[0].metadata["okf_type"] == "Strategy"


def test_strict_value_also_attaches(monkeypatch):
    monkeypatch.setenv("DREAM_PROVENANCE", "strict")
    items = _extract(_StubClient([_VALID]))
    assert items is not None and "provenance" in items[0].metadata


def test_retry_behavior_unchanged_with_flag_on(monkeypatch):
    monkeypatch.setenv("DREAM_PROVENANCE", "1")
    c = _StubClient(["this is not json {{{", _VALID])
    items = _extract(c)
    assert items is not None and len(items) == 1
    assert c.calls == 2                          # retry still fires once
    assert items[0].metadata["provenance"]["attributed_to"] == "s"


# --------------------------------------------------------------------------- #
# §B — worker-side strict quarantine
# --------------------------------------------------------------------------- #
class _DeleteAwareStore(InMemoryStore):
    """InMemoryStore subclass — exposes idempotent ``delete()`` returning bool."""

    def delete(self, item_id: str) -> bool:
        if item_id in self._items:
            del self._items[item_id]
            self._order = [i for i in self._order if i != item_id]
            return True
        return False


def _mk_item(item_id: str, content: str, *, source: str = "daydream",
             metadata: dict | None = None) -> MemoryItem:
    return MemoryItem(
        item_id=item_id, content=content, timestamp=1000.0, relevancy=1.0,
        session_id="s1", source=source, tags=[], embedding=None, tokens=0,
        version=1, metadata=dict(metadata or {}),
    )


def _store_with(*items: MemoryItem) -> _DeleteAwareStore:
    s = _DeleteAwareStore()
    for it in items:
        s.write(it)
    return s


_CAPSULE = {"provenance": {"attributed_to": "s1", "excerpt": "x",
                           "extracted_at": 1.0, "model": "stub"}}


@pytest.fixture(autouse=True)
def _offline_worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolated basedir, no network FS, no LLM passes, no TTL."""
    base = tmp_path / "memory-store"
    base.mkdir()
    monkeypatch.setenv("MEMORY_STORE", str(base))
    monkeypatch.setattr("memeval.dreaming.worker._is_network_fs", lambda path: False)
    monkeypatch.setattr("memeval.dreaming._state._is_network_fs", lambda path: False)
    monkeypatch.setenv("DREAM_ITEM_RETENTION_DAYS", "0")
    monkeypatch.setenv("DREAM_CONTRADICTION_MAX_CALLS", "0")
    monkeypatch.setenv("DREAM_GOVERNANCE_MAX_CALLS", "0")
    monkeypatch.setenv("DREAM_DEDUP_NEIGHBORHOOD", "0")
    monkeypatch.setenv("DREAM_CONTRADICTION_NEIGHBORHOOD", "0")
    monkeypatch.setattr(
        worker_module, "_make_llm_client",
        lambda: _StubClient([""]),
    )


@pytest.fixture
def spy_emit(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    captured: list[tuple[str, dict[str, Any]]] = []

    def _fake(event_type: str, **fields: Any) -> None:
        captured.append((event_type, fields))

    monkeypatch.setattr("memeval.dreaming.worker.emit", _fake)
    monkeypatch.setattr("memeval.dreaming._state.emit", _fake)
    return captured


def test_strict_quarantines_provenance_less_daydream_lessons(monkeypatch, spy_emit):
    monkeypatch.setenv("DREAM_PROVENANCE", "strict")
    store = _store_with(_mk_item("a", "same lesson"), _mk_item("b", "same lesson"))
    summary = DreamingWorker(store).run()
    # Both quarantined: neither participates, so the duplicate pair is NOT
    # dedup-retired and the store is untouched (non-destructive).
    assert {it.item_id for it in store.all()} == {"a", "b"}
    assert summary["counts"]["total_items"] == 0
    q = [e for e in spy_emit if e[0] == "dream.provenance_quarantined"]
    assert len(q) == 1
    assert q[0][1] == {"n_items": 2, "item_ids": ["a", "b"]}


def test_attach_only_flag_grandfathers_provenance_less_items(monkeypatch, spy_emit):
    monkeypatch.setenv("DREAM_PROVENANCE", "1")
    store = _store_with(_mk_item("a", "same lesson"), _mk_item("b", "same lesson"))
    DreamingWorker(store).run()
    # Non-strict: nothing quarantined; lexical dedup proceeds as today.
    assert len(store.all()) == 1
    assert not any(e[0] == "dream.provenance_quarantined" for e in spy_emit)


def test_flag_off_no_quarantine(monkeypatch, spy_emit):
    monkeypatch.delenv("DREAM_PROVENANCE", raising=False)
    store = _store_with(_mk_item("a", "same lesson"), _mk_item("b", "same lesson"))
    DreamingWorker(store).run()
    assert len(store.all()) == 1
    assert not any(e[0] == "dream.provenance_quarantined" for e in spy_emit)


def test_strict_spares_provenanced_and_non_daydream_items(monkeypatch, spy_emit):
    monkeypatch.setenv("DREAM_PROVENANCE", "strict")
    store = _store_with(
        _mk_item("a", "same lesson", metadata=_CAPSULE),
        _mk_item("b", "same lesson", metadata=_CAPSULE),
        _mk_item("c", "session note", source="session"),
    )
    DreamingWorker(store).run()
    # Provenanced daydream pair participates (one retired by dedup); the
    # non-daydream item is not a "lesson" and is never quarantined.
    remaining = {it.item_id for it in store.all()}
    assert "c" in remaining and len(remaining) == 2
    assert not any(e[0] == "dream.provenance_quarantined" for e in spy_emit)


class _CrossPairStub:
    """Neighborhood-pass stub: always claims (a, noprov) is a pair — a
    cross-membership judgment naming the quarantined item as one member."""

    model = "stub"

    def __init__(self) -> None:
        self.calls = 0

    def complete(self, prompt, *, system, max_tokens):
        self.calls += 1
        return Completion(
            text='{"pairs":[{"a_id":"a","b_id":"noprov","rationale":"dup"}]}',
            tokens_in=1, tokens_out=1,
        )


def test_strict_quarantine_survives_default_on_neighborhood_passes(monkeypatch, spy_emit):
    """The neighborhood dedup + contradiction passes (DEFAULT ON) re-fetch
    neighbors via store.search(), which resurfaces quarantined items the
    working-set filter removed. The exclude_ids seam must keep them out of
    the LLM batch so a cross-membership pair can never delete them."""
    monkeypatch.setenv("DREAM_PROVENANCE", "strict")
    monkeypatch.delenv("DREAM_DEDUP_NEIGHBORHOOD", raising=False)          # default ON
    monkeypatch.delenv("DREAM_CONTRADICTION_NEIGHBORHOOD", raising=False)  # default ON
    monkeypatch.setenv("DREAM_CONTRADICTION_MAX_CALLS", "1")  # dedup shares this budget
    stub = _CrossPairStub()
    monkeypatch.setattr(worker_module, "_make_llm_client", lambda: stub)
    store = _store_with(
        # Distinct normalized contents: lexical dedup retires nothing, so the
        # neighborhood passes are the only mutation path under test.
        _mk_item("a", "pin the judge model before benchmarking", metadata=_CAPSULE),
        _mk_item("b", "always pin the judge model before benchmarks", metadata=_CAPSULE),
        _mk_item("noprov", "pin the judge model before benchmarking runs"),
    )
    DreamingWorker(store).run()
    # Both passes really ran an LLM batch (the defect is unreachable if the
    # neighborhood was thin and the call skipped)...
    assert stub.calls >= 1
    # ...and the (a, noprov) pair was rejected by batch-id validation because
    # noprov never entered the batch: nothing is deleted.
    assert {it.item_id for it in store.all()} == {"a", "b", "noprov"}
    assert any(e[0] == "dream.dedup_invalid_id_dropped" for e in spy_emit)
    q = [e for e in spy_emit if e[0] == "dream.provenance_quarantined"]
    assert len(q) == 1
    assert q[0][1] == {"n_items": 1, "item_ids": ["noprov"]}
