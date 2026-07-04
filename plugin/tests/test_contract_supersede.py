"""The supersession-filter wiring in ``build_store`` (``$MEMORY_SUPERSEDE``, ADR-storage-015).

By default (no ``$MEMORY_SUPERSEDE``) the recall path is untouched — ``build_store`` returns
the routed store unwrapped, so current behavior is byte-identical. When the flag is set, the
store is wrapped OUTERMOST in a ``SupersedeFilterStore``: ``search`` hides rows whose metadata
carries ``superseded_by`` (the audit rows the dreaming worker retains instead of deleting
contradiction losers), ``search(..., include_superseded=True)`` opts back in, and ``get`` /
``all`` stay raw. Observability attrs are carried forward. Stdlib + pytest only.
"""

from __future__ import annotations

import pytest

from cookbook_memory.core.contract import build_store


def _clear_env(monkeypatch):
    monkeypatch.delenv("VOYAGE_API_KEY", raising=False)
    monkeypatch.delenv("MEMEVAL_LOCAL_ANN", raising=False)
    monkeypatch.setenv("MEMORY_PROFILE", "fusion")  # force the fully-offline profile
    for flag in ("MEMORY_RERANK", "MEMORY_COVERAGE_RERANK", "MEMORY_QUERY_EXPAND",
                 "MEMORY_FUSE", "MEMORY_SUPERSEDE"):
        monkeypatch.delenv(flag, raising=False)


def test_default_is_unwrapped(monkeypatch, tmp_path):
    _clear_env(monkeypatch)
    store = build_store(str(tmp_path / "s"))
    assert type(store).__name__ == "RouterStore"


@pytest.mark.parametrize("off", ["none", "off", "", "0", "false"])
def test_off_values_do_not_wrap(monkeypatch, tmp_path, off):
    _clear_env(monkeypatch)
    monkeypatch.setenv("MEMORY_SUPERSEDE", off)
    store = build_store(str(tmp_path / "s"))
    assert type(store).__name__ == "RouterStore"


def test_flag_wraps_and_preserves_attrs(monkeypatch, tmp_path):
    _clear_env(monkeypatch)
    monkeypatch.setenv("MEMORY_SUPERSEDE", "1")
    store = build_store(str(tmp_path / "s"))
    assert type(store).__name__ == "SupersedeFilterStore"
    # observability stamps survive the wrap (the plugin reads these off the returned store)
    assert store.profile_name == "fusion"
    assert hasattr(store, "recall_min_score")


def test_search_hides_superseded_rows_but_get_all_stay_raw(monkeypatch, tmp_path):
    _clear_env(monkeypatch)
    monkeypatch.setenv("MEMORY_SUPERSEDE", "1")
    from memeval.schema import MemoryItem
    from memeval.stores.supersede import SUPERSEDED_AT, SUPERSEDED_BY

    store = build_store(str(tmp_path / "s"))
    store.write(MemoryItem(item_id="live", content="always run ruff before committing",
                           timestamp=1.0))
    store.write(MemoryItem(
        item_id="loser", content="never run ruff before committing", timestamp=1.0,
        metadata={SUPERSEDED_BY: "live", SUPERSEDED_AT: 5.0},
    ))
    hits = store.search("ruff committing", k=5)
    ids = {h.item_id for h in hits}
    assert "live" in ids
    assert "loser" not in ids
    # audit escape hatch + raw by-id/scan access still reach the retained row
    audit_ids = {h.item_id for h in store.search("ruff committing", k=5, include_superseded=True)}
    assert "loser" in audit_ids
    assert store.get("loser") is not None
    assert "loser" in {it.item_id for it in store.all()}
