---
id: ADR-storage-014
domain: storage
title: Cross-backend RRF fusion wrapper — skip routing on read, fuse every backend; off by default
status: Accepted
date: 2026-07-03
contract: false
supersedes: none
superseded_by: none
owner: cookbook-improvement-loop
origin: Elastic Atlas (open-sourced 2026-06-30) + ES|QL FUSE (RRF rank_constant 60); cookbook-improvement-loop Tier-1 gate
---

# ADR-storage-014: Cross-backend RRF fusion wrapper (skip routing on read)

**Status:** Accepted · **Date:** 2026-07-03 · **Contract:** no
**Supersedes:** none · **Superseded by:** none

## Context

`RouterStore` classifies each query to ONE backend, so a misclassification costs the whole
recall. Elastic's Atlas ([Agent memory with Elasticsearch](https://www.elastic.co/search-labs/blog/agent-memory-elasticsearch),
open-sourced 2026-06-30) skips routing entirely: it queries every index and merges the ranked
lists with Reciprocal Rank Fusion (ES|QL `FUSE`, `rank_constant` 60), beating router-style
setups. RRF is rank-based, so it is robust to the per-backend score-scale differences that
make score fusion fragile here (fts5/markdown BM25 is unbounded; vector cosine is [0, 1]).

## Decision

Add `FusionStore` ([`memeval/stores/fusion.py`](../../eval/memeval/stores/fusion.py)): wrap the
routed store, fan each `search` out to EVERY registered backend at depth `max(k, 20)`, fuse by
`sum over backends of 1/(60 + rank)` (1-based rank, canonical RRF — same convention as the
router's internal `_FusionRetriever`), de-duplicate by `item_id` summing contributions, return
the top-k. `write`/`get`/`all`/`delete` delegate to the inner routed store untouched, so dedup +
write-routing are unchanged. Wired into the recall seam behind an env flag, **off by default**:

- `$MEMORY_FUSE=1` (or `true`/`rrf`) — enable.
- unset / `0` / `off` / `false` / `none` — routed reads unchanged (default).

Innermost in the wrapper chain (fusion replaces the routed read itself; expansion/coverage/rerank
compose over it). The backends registry is passed in by `contract.py` at construction because
`RouterStore` does not expose it. Fused reads query the raw backends, so the router's per-route
score floor does not apply on this path. The Tier-1 gate gains `--fuse`. Lazy import; offline
default byte-identical.

## Evidence (Tier-1 gate)

158 items, 18 real queries, judge pinned `gpt-4o-mini`, k=5:

| profile | baseline p@5 | fuse p@5 | Δ | useful-hit-rate | verdict |
|---|---|---|---|---|---|
| fusion | 0.456 | **0.533** | +0.077 | 0.944 | PASS (≥ base+0.05) |
| accuracy | 0.633 | 0.644 | +0.011 | 0.833 → 1.0 | under the +0.05 bar |

A real, **free** lift on the offline `fusion` profile — skipping the route decision on read beats
trusting it. `accuracy` doesn't regress (useful-hit-rate rises to 1.0) but sits under the bar.
Tier-2 (shared consolidation gate, no-regression): transferable 1.0, actionable 1.0, yield 18 —
all bars cleared (read-time wrapper; the store and write path are unchanged). Mechanism covered by
[`test_fusion.py`](../../eval/memeval/stores/tests/test_fusion.py) (RRF math, dedup, delegation).

## Consequences

- Approved as an **opt-in, fusion-profile** feature (zero LLM cost, like coverage). Default
  behavior byte-identical: no `$MEMORY_FUSE` → no import, routed reads untouched. Pays N×
  backend searches per recall.
- Overlaps the `fusion` PROFILE's `_FusionRetriever` (ADR-storage-003), which already fuses when
  the classifier routes to it; this wrapper fuses on EVERY query regardless of profile/routing,
  isolating the "is routing itself the bottleneck" question — the gate answered: routing costs
  ~0.08 p@5 on the offline profile.
- Not Tier-3-confirmed. Tier-1/2 are necessary, not sufficient.
