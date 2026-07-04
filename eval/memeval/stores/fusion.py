"""Cross-backend RRF fusion — skip routing on the read path, fuse every backend.

The router classifies each query to ONE backend, so a misclassification costs the whole
recall. Elastic's Atlas (open-sourced 2026-06) skips routing entirely: it queries every
index and merges the ranked lists with Reciprocal Rank Fusion (ES|QL ``FUSE``,
``rank_constant`` 60), beating router-style setups. :class:`FusionStore` is that
adaptation over our stack: wrap the routed store, fan each query out to EVERY registered
backend, and RRF-merge the results — the routed WRITE path (dedup + write-routing) is
untouched.

* :class:`FusionStore` — search each backend at depth ``max(k, 20)``, fuse by
  ``sum over backends of 1/(60 + rank)`` with **1-based** rank (canonical RRF, matching
  the router's own ``_FusionRetriever``), de-duplicate by ``item_id`` summing the
  contributions, and return the top-k (fused score + rank reset ``0..k-1``).
"""

from __future__ import annotations

from typing import Any, Optional

from ..protocols import MemoryStore

#: Canonical RRF rank constant (Elastic ES|QL FUSE default).
_RRF_K = 60
#: Per-backend fan-out floor: each backend is searched to depth ``max(k, _FETCH)``.
_FETCH = 20


class FusionStore:
    """RRF-fuse every backend's ranked results; delegate writes to the routed inner store."""

    def __init__(self, inner: MemoryStore, backends: dict[str, MemoryStore]) -> None:
        self._inner = inner
        self._backends = backends

    def write(self, item) -> None:
        self._inner.write(item)

    def get(self, item_id: str):
        return self._inner.get(item_id)

    def all(self) -> list:
        return self._inner.all()

    def delete(self, item_id: str) -> bool:
        return self._inner.delete(item_id)

    def search(self, query: str, *, k: int = 5, as_of: Optional[float] = None, **kwargs) -> list:
        if k <= 0:
            return []
        depth = max(k, _FETCH)
        agg: dict[str, list[Any]] = {}  # item_id -> [fused_score, first-seen hit]
        for backend in self._backends.values():
            for position, hit in enumerate(backend.search(query, k=depth, as_of=as_of, **kwargs)):
                contrib = 1.0 / (_RRF_K + position + 1)  # 1-based rank (canonical RRF)
                if hit.item_id in agg:
                    agg[hit.item_id][0] += contrib
                else:
                    agg[hit.item_id] = [contrib, hit]
        ranked = sorted(agg.values(), key=lambda e: e[0], reverse=True)[:k]
        out = []
        for i, (fused, hit) in enumerate(ranked):
            try:
                hit.score = fused
                hit.rank = i
            except Exception:
                pass
            out.append(hit)
        return out


__all__ = ["FusionStore"]
