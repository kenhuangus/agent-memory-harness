---
id: ADR-storage-015
domain: storage
title: Supersession chains — retain contradiction losers as recall-invisible audit rows; off by default
status: Accepted
date: 2026-07-04
contract: false
supersedes: none
superseded_by: none
owner: cookbook-improvement-loop
origin: Elastic Atlas (supersedes_id/superseded_by/superseded_at; recall must_not exists superseded_by) + TOKI arXiv 2606.06240 (losing facts kept as audit rows lifted LoCoMo +0.86)
---

# ADR-storage-015: Supersession chains (retain contradiction losers as audit rows)

**Status:** Accepted · **Date:** 2026-07-04 · **Contract:** no
**Supersedes:** none · **Superseded by:** none

## Context

The dream contradiction pass (Job 2) hard-deletes the loser of every adjudicated pair. That
is irreversible: a wrong adjudication silently destroys the fact, and there is no way to
replay or audit why a memory disappeared. Elastic Atlas instead marks the loser superseded
(`superseded_by`/`superseded_at`, winner gets `supersedes_id`) and filters recall on
`must_not exists superseded_by` with an `include_superseded` audit escape hatch; TOKI
(arXiv 2606.06240) found retaining losers as audit rows both lifted LoCoMo accuracy (+0.86)
and made adjudication replayable via keyed logging.

## Decision

One env flag, `$MEMORY_SUPERSEDE`, **off by default** (off ⇒ losers deleted byte-identically
to today). On (`1`/`true`/`on`), two seams:

- **Write side** — the worker's contradiction-mutation step
  ([`memeval/dreaming/worker.py`](../../eval/memeval/dreaming/worker.py), `_supersede_pair`):
  instead of `store.delete(loser)`, the loser is re-written with metadata
  `superseded_by=<winner id>` + `superseded_at=<dream-run now>` and the winner with
  `supersedes_id=<loser id>` (plain `MemoryItem.metadata` entries — no schema change).
  Emits `dream.supersede` per pair. The loser id still lands in `contradicted_loser_ids`,
  so the 5-set mutation-disjointness invariant and all downstream working-set exclusions
  are IDENTICAL to the delete path. Superseded rows are unconditionally excluded from the
  worker's working set on later runs — audit rows are inert to TTL/dedup/contradiction/
  governance (they can only exist if the flag was ever on, so flag-off stores are
  byte-identical through the filter).
- **Read side** — `SupersedeFilterStore`
  ([`memeval/stores/supersede.py`](../../eval/memeval/stores/supersede.py)), wired
  OUTERMOST in the plugin contract seam (`_maybe_wrap_supersede`; outermost because the
  fusion wrapper reads raw backends and would bypass any inner placement): `search` drops
  hits whose metadata carries `superseded_by`; `search(..., include_superseded=True)` is
  the audit escape hatch; `get`/`all` stay raw so audit tooling always reaches retained
  rows. The first fetch is the plain inner top-k — a store with no superseded rows returns
  byte-identical results; only an actual drop triggers the deeper backfill fetch.

## Consequences

- Default behavior byte-identical (flag off; new wrapper not constructed; delete loop
  untouched). Opt-in keeps contradiction adjudications reversible and auditable.
- The loser-side chain (`superseded_by`) is authoritative; the winner-side `supersedes_id`
  is a convenience pointer and keeps only the latest loser when one winner beats several.
- Yield counters that scan `store.all()` (e.g. the Tier-2 consolidation gate) will count
  retained audit rows when the flag was on for the dream run being measured.
- Not gate-certified in this PR: Tier-2 consolidation gate + the deterministic Tier-1
  no-regression check (18 fixture queries, flag off vs on, identical id lists) run
  post-review per the loop procedure.
