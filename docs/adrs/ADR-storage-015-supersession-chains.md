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
replay or audit why a memory disappeared. Elastic Atlas
([Agent memory with Elasticsearch](https://www.elastic.co/search-labs/blog/agent-memory-elasticsearch),
open-sourced 2026-06-30) instead marks the loser superseded
(`superseded_by`/`superseded_at`, winner gets `supersedes_id`) and filters recall on
`must_not exists superseded_by` with an `include_superseded` audit escape hatch; TOKI
([arXiv 2606.06240](https://arxiv.org/abs/2606.06240)) found retaining losers as audit rows
both lifted LoCoMo accuracy (+0.86) and made adjudication replayable via keyed logging.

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

## Evidence (gates)

**Gate A (Tier-2 consolidation, flag ON) — PASS.** A1 — reconstructed certified Tier-2
procedure (exact replica of `.t2-wave1.sh`, the run whose numbers ADR-storage-014 cites as
prior Tier-2 certification: `.venv/bin/python eval/tools/extract_ab.py --variants V6
--sessions 12 --judge`, judge PINNED `openai/gpt-4o-mini`, shared `consolidation_gate._judge`),
run with `MEMORY_SUPERSEDE=1`, verbatim: "input: 12 session chunks (12000 chars each)" /
"yield: 15 memories" / "transferable_fraction: 1.0" / "actionable_fraction: 1.0". A2 — real
dream-worker run over an ext4 copy of the ADR-011..014 fixture store with `MEMORY_SUPERSEDE=1`
(batch contradiction path, `DREAM_CONTRADICTION_NEIGHBORHOOD=0`, because the fixture's stored
vectors are 1024-dim Voyage rows): 6 contradiction pairs adjudicated, verbatim "post-dream
items: 156 | superseded (retained losers): 6 | winners carrying supersedes_id: 6", 6
`dream.supersede` events in the run diary (each with `loser_id`/`winner_id`/`superseded_at`),
and "DREAM_RUN_RESULT: COMPLETED_NO_DISJOINTNESS_ABORT" — the 5-set mutation-disjointness
invariant held with losers retained. A3 — `eval/tools/consolidation_gate.py --judge --sample 60`
(pinned judge) on the post-dream flag-ON copy (treatment): transferable 0.983 / actionable
0.783 / "RESULT: PASS"; on the untouched fixture (control): transferable 0.983 / actionable
0.767 / "RESULT: PASS" — retained audit rows do not degrade the consolidation bars.

**Gate B (retrieval no-regression, deterministic, no judge) — PASS.** Fixture store
`C:\Users\kenhu\agent-memory-harness\results\vsympy_sympy_sequence-plugin-dreamed-8c48b84-1\_memory\.cookbook-memory`,
procedure mirrors `eval/tools/recall_precision_gate.py` (the ADR-011..014 fixture procedure):
items loaded via contract `build_store().all()`, rebuilt into a fresh offline store (fixture's
stored vectors are 1024-dim Voyage rows; offline default is 256-dim, so direct search over the
stored vectors is unusable offline — the rebuild re-embeds with the offline hash embedder),
then the 18 real fixture queries run at k=5 twice over the SAME rebuilt store: arm OFF = the
rebuilt store as-is; arm ON = wrapped in `SupersedeFilterStore`, exactly what
`$MEMORY_SUPERSEDE=1` adds at the contract seam (seam type verified via `build_store`: flag
OFF → `RouterStore`, flag ON → `SupersedeFilterStore`). Verbatim: "items: 158 | superseded
rows in fixture: 0 | queries: 18 | k=5" / "identical_id_lists: True (18/18 queries identical)"
/ "GATE_B_RESULT: PASS". Flag-off and flag-on reads are byte-identical on a store with no
superseded rows.

## Consequences

- Default behavior byte-identical (flag off; new wrapper not constructed; delete loop
  untouched). Opt-in keeps contradiction adjudications reversible and auditable.
- The loser-side chain (`superseded_by`) is authoritative; the winner-side `supersedes_id`
  is a convenience pointer and keeps only the latest loser when one winner beats several.
- Yield counters that scan `store.all()` (e.g. the Tier-2 consolidation gate) will count
  retained audit rows when the flag was on for the dream run being measured.
- Gate-certified above (Tier-2 consolidation with the flag on + deterministic retrieval
  no-regression). Not Tier-3-confirmed; the gates are necessary, not sufficient.
