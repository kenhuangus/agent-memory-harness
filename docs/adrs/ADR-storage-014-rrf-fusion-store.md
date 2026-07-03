---
id: ADR-storage-014
domain: storage
title: Cross-backend RRF fusion wrapper — skip routing on read, fuse every backend; off by default
status: Proposed
date: 2026-07-03
contract: false
supersedes: none
superseded_by: none
owner: cookbook-improvement-loop
origin: Elastic Atlas (open-sourced 2026-06-30) + ES|QL FUSE (RRF rank_constant 60); cookbook-improvement-loop Tier-1 gate
---

# ADR-storage-014: Cross-backend RRF fusion wrapper (skip routing on read)

**Status:** Proposed · **Date:** 2026-07-03 · **Contract:** no
**Supersedes:** none · **Superseded by:** none

## Context

`RouterStore` classifies each query to ONE backend, so a misclassification costs the whole
recall. Elastic's Atlas skips routing entirely: it queries every index and merges the ranked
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

## Evidence

Pending a Tier-1 gate run (`--fuse` vs baseline; judge pinned `gpt-4o-mini`). Mechanism covered by
[`test_fusion.py`](../../eval/memeval/stores/tests/test_fusion.py) (RRF math, dedup, delegation).

## Consequences

- Opt-in only; default behavior byte-identical. Pays N× backend searches per recall (zero LLM
  cost — like coverage, unlike expansion/rerank).
- Overlaps the `fusion` PROFILE's `_FusionRetriever` (ADR-storage-003), which already fuses when
  the classifier routes to it; this wrapper fuses on EVERY query regardless of profile/routing,
  isolating the "is routing itself the bottleneck" question for the gate.
- Not Tier-1-approved yet. Accept or reject on gate numbers.
