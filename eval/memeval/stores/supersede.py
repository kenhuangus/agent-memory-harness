"""Supersession chains — retain contradiction losers as recall-invisible audit rows.

Elastic Atlas keeps a losing fact instead of deleting it: the loser gains
``superseded_by`` / ``superseded_at``, the winner gains ``supersedes_id``, and every
recall filters on ``must_not exists superseded_by`` with an ``include_superseded``
escape hatch for audit tooling. TOKI (arXiv 2606.06240) found retaining losers as
audit rows both lifted LoCoMo accuracy and made contradiction adjudication replayable.

This module is the single home for that vocabulary:

* metadata keys — ``SUPERSEDED_BY`` / ``SUPERSEDED_AT`` on the loser,
  ``SUPERSEDES_ID`` on the winner (plain :class:`~memeval.schema.MemoryItem`
  ``metadata`` entries; no schema change).
* :func:`is_superseded` — the shared predicate every consumer uses.
* :class:`SupersedeFilterStore` — the read-path wrapper (``$MEMORY_SUPERSEDE=1``,
  wired in the plugin contract seam): ``search`` drops superseded hits;
  ``get`` / ``all`` stay RAW so audit tooling always sees the retained rows.

The first fetch is exactly the inner top-``k`` — when nothing in it is superseded the
inner result is returned untouched, so a store with no superseded rows (every store
today) is byte-identical to the unwrapped read. Only an actual drop triggers the
deeper backfill fetch.
"""

from __future__ import annotations

from typing import Any, Optional

from ..protocols import MemoryStore
from ..schema import MemoryItem, RetrievedItem

#: Loser-side marker: item_id of the contradiction winner that superseded this row.
SUPERSEDED_BY = "superseded_by"
#: Loser-side marker: dream-run timestamp (epoch seconds) when supersession happened.
SUPERSEDED_AT = "superseded_at"
#: Winner-side marker: item_id of the loser this row superseded (audit convenience;
#: the loser-side chain is authoritative — a repeat winner keeps only its latest).
SUPERSEDES_ID = "supersedes_id"

#: Extra depth fetched only when superseded rows crowded the top-k (backfill pass).
_BACKFILL_OVERFETCH = 20


def is_superseded(item: Optional[MemoryItem]) -> bool:
    """True iff ``item`` carries a supersession marker (it lost a contradiction)."""
    if item is None:
        return False
    return bool((getattr(item, "metadata", None) or {}).get(SUPERSEDED_BY))


class SupersedeFilterStore:
    """Hide superseded audit rows from ``search``; everything else delegates raw.

    ``search(..., include_superseded=True)`` is the audit escape hatch — it returns
    the inner hits untouched. ``get`` / ``all`` / ``write`` / ``delete`` delegate
    unfiltered on purpose: superseded rows are RETAINED data, and by-id / full-scan
    access is how audit tooling reaches them.
    """

    def __init__(self, inner: MemoryStore) -> None:
        self._inner = inner

    def write(self, item: MemoryItem) -> None:
        self._inner.write(item)

    def get(self, item_id: str) -> Optional[MemoryItem]:
        return self._inner.get(item_id)

    def all(self) -> list[MemoryItem]:
        return self._inner.all()

    def delete(self, item_id: str) -> bool:
        return self._inner.delete(item_id)

    def search(
        self,
        query: str,
        *,
        k: int = 5,
        as_of: Optional[float] = None,
        include_superseded: bool = False,
        **kwargs: Any,
    ) -> list[RetrievedItem]:
        hits = self._inner.search(query, k=k, as_of=as_of, **kwargs)
        if include_superseded:
            return hits
        live = [h for h in hits if not is_superseded(h.item)]
        if len(live) == len(hits):
            return hits  # nothing dropped — byte-identical to the unwrapped read
        # Superseded rows crowded the top-k: backfill from a deeper fetch so the
        # caller still gets up to k live hits instead of a silently short list.
        deeper = self._inner.search(
            query, k=k + _BACKFILL_OVERFETCH, as_of=as_of, **kwargs
        )
        live = [h for h in deeper if not is_superseded(h.item)][:k]
        for i, h in enumerate(live):
            try:
                h.rank = i
            except Exception:
                pass
        return live


__all__ = [
    "SUPERSEDED_BY",
    "SUPERSEDED_AT",
    "SUPERSEDES_ID",
    "is_superseded",
    "SupersedeFilterStore",
]
