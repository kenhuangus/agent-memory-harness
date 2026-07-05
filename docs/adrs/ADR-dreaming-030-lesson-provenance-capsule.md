---
id: ADR-dreaming-030
domain: dreaming
title: Provenance capsule on distilled lessons — code-side attach + strict-only quarantine, default off
status: Accepted
date: 2026-07-04
contract: false
supersedes: none
superseded_by: none
owner: cookbook-improvement-loop
origin: suggestion idea 4 (Atlas supporting_episode_ids; Mem0 attributed_to; EMBER arXiv 2606.05894 verbatim excerpts)
---

# ADR-dreaming-030: Provenance capsule on distilled lessons

**Status:** Accepted · **Date:** 2026-07-04 · **Contract:** no
**Supersedes:** none · **Superseded by:** none

## Context

Every memory the daydream extraction writes is a distilled lesson with no machine-readable
link back to where it came from. Atlas-style consolidation attaches supporting episode ids to
every distilled fact, Mem0 (v2.0.8+) added `attributed_to`, and EMBER stores a verbatim source
excerpt with every retained memory. Without provenance, a downstream consolidation pass cannot
distinguish a grounded lesson from an unattributable one, and an operator cannot trace a bad
lesson back to its source transcript. The extraction prompt is sha256-pinned
(ADR-dreaming-023), so provenance must be attached **code-side** — the prompt must not change.

## Decision

`$DREAM_PROVENANCE` env flag, **default OFF** (unset/`0`/off/false/none ⇒ written items are
byte-identical to pre-030 behavior).

- **Attach (any truthy value, `"1"` or `"strict"`)** — after parse/validate in
  `extract_memories` (`_extract.py`), every produced `MemoryItem` gets
  `metadata["provenance"]`:
  - `attributed_to` — the source `session_id`;
  - `excerpt` — a verbatim prefix of the **redacted** source chunk, capped at
    `_PROVENANCE_EXCERPT_MAX_LEN` (500 chars);
  - `extracted_at` — the extraction `now`;
  - `model` — the extraction client's model id.
  The capsule rides the existing `MemoryItem.metadata` extras dict (`schema.py`), the same
  seam `okf_type` already uses; no schema, store, or retrieval-path change.
- **Quarantine (`"strict"` ONLY)** — in the dream worker's consolidation input path
  (`worker.run()`, immediately after the store read), a `source == "daydream"` item with no
  `provenance` metadata key is routed to a quarantine set: it stays in the store untouched
  but does not participate in the pass, so no consolidation mutation can act on an
  unattributed lesson. One `dream.provenance_quarantined` event carries the count + sorted
  ids. Grandfathering is explicit: `"1"` (attach-only) and unset quarantine **nothing**, so
  pre-030 items (no provenance field at all) are exempt unless an operator opts into strict.
  Invisibility is enforced at **two** seams: (1) quarantined items are dropped from the
  worker's working set, and (2) their ids are passed as `exclude_ids` to the neighborhood
  dedup/contradiction passes (both default-on), which re-fetch neighbors via `store.search()`
  and would otherwise resurface quarantined items into their LLM batches as deletable
  neighbors. A quarantined item can therefore be neither a pair loser nor a pair winner, so
  quarantined ids cannot appear in the five mutation-disjoint sets — the ADR-002
  disjointness invariant is untouched.

## Evidence

- Deterministic (`test_provenance.py`, StubClient): flag off ⇒ metadata is exactly the pre-030
  `{extracted_from, okf_type}` surface; flag on ⇒ capsule fields verified (attributed_to ==
  session_id, excerpt a verbatim ≤500-char substring of the redacted chunk, timestamp+model
  set); validate-retry behavior unchanged with the flag on; strict quarantines a
  provenance-less daydream duplicate pair (store untouched, event emitted) while `"1"` and
  unset leave dedup behavior identical to today; provenanced daydream items and non-daydream
  items are never quarantined; with the neighborhood dedup + contradiction passes at their
  DEFAULT-ON settings and a stub LLM asserting a cross-membership (participant, quarantined)
  pair, the quarantined item survives the run — the pair is rejected by batch-id validation
  because `exclude_ids` kept the quarantined item out of the LLM batch.
- Gate A (Tier-2). Run: `eval/tools/extract_ab.py --variants V6 --sessions 4 --judge`
  (judge pinned `openai/gpt-4o-mini` in `extract_ab.py`) with `DREAM_PROVENANCE=1`, log
  `/home/kenhu/.w5-prov-gatea.log`. Verbatim: `input: 4 session chunks (12000 chars each)`;
  `=== variant V6 ===`;
  `yield: 11 memories | okf_type: {'Fix': 2, 'Strategy': 2, 'Decision': 1, 'Mistake': 2, 'Bug': 2, 'Convention': 2}`;
  `transferable_fraction: 1.0`; `actionable_fraction:   1.0`;
  `SPOT-CHECK PASS: 4 items, all carry provenance capsule` (same extraction path, flag on,
  every written item carries the capsule). The prompt is unchanged (sha256-pinned) so
  extraction quality is unchanged by construction; thresholds transferable ≥ 0.50,
  actionable ≥ 0.50, yield ≥ 1 all met.
- Gate B (unit tests; WSL venv, `DREAM_PROVENANCE` unset, log
  `/home/kenhu/.w5-prov-gateb2.log`): `eval/memeval/dreaming/tests/test_provenance.py` →
  `9 passed in 4.47s`, including `test_flag_off_items_byte_identical_no_provenance_key`
  asserting `metadata == {"extracted_from": "s", "okf_type": "Strategy"}` with no
  `provenance` key — flag-off byte-identity; plus capsule attach, retry-unchanged, strict
  quarantine, and grandfathering (`"1"`/unset quarantine nothing).

## Consequences

- Default-off ⇒ zero behavior change until the team enables it; default-on (`"1"`) is
  non-destructive (attach-only, quarantine nothing).
- No new module-top imports and no new `_extract.py` events, so the architecture-guard
  allowlists are unchanged; the worker-side `dream.provenance_quarantined` event is outside
  the pinned `dream.governance_*` allow-set.
- Not Tier-3-confirmed. Follow-ups: surface quarantine counts in `dream.summary`, and a
  re-attribution path that lets a quarantined lesson earn provenance instead of staying
  quarantined forever.
