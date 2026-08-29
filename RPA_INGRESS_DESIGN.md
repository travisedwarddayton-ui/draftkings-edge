# RPA Odds Ingress — Architecture (replaces the Claude-vision idea)

> **Decision.** Fill the `DraftKingsSource` stub with **headless-browser network
> interception (open-source RPA: Playwright)**, *not* screenshot→Claude-vision.
> The odds already exist as **structured JSON** inside DraftKings' own frontend
> XHR/fetch traffic. Reading pixels with a vision model is a strictly worse way
> to obtain numbers that are sitting in the network layer as typed data.
>
> Vision is **demoted**, not deleted: it moves off the per-poll hot path and
> becomes an *optional, cold-path* aid inside the one-time **discovery** step
> (see §5). Runtime ingress is 100% deterministic RPA.
>
> This document is the contract. Nothing about DK's real endpoints or payload
> schema is invented here — see §4/§5. The adapter **fails closed** (raises,
> exactly like today's stub) whenever it cannot obtain verified structured data.

---

## 0. Why RPA-over-network beats vision

| | screenshot → Claude vision | **Playwright network interception (chosen)** |
|---|---|---|
| Data obtained | OCR of rendered pixels | the site's own JSON payload, typed |
| Correctness on fast-moving live odds | OCR/hallucination risk per number | exact source values |
| Latency / cost | model round-trip + $ per poll | sub-second, free, local |
| Determinism / audit | non-reproducible | raw payload archived + replayable |
| Where an LLM helps | every poll, every number (hot path) | once, to infer *structure* (cold path, §5) |

The insight: an LLM should infer the **schema once**, not read the **values every time**.

---

## 1. Two-process split (rules #6 isolation, #8 microservice)

The `OddsSource` interface is **pull-based** and expected to be fast
(`fetch_lines(event_ids, now) -> [MarketLine]` returns one snapshot). A browser
session is **slow, stateful, and must stay warm** (auth cookies, anti-bot
fingerprint, TLS session). Coupling them would block the fast loop on a slow
browser and re-pay session-warmup on every call. So we decouple:

```
                          ┌──────────────────────────────────────────────┐
   ⟦RPA⟧  capture-worker  │  Playwright + Chromium (isolated container)   │
   (microservice #4)      │  • keeps ONE warm session                     │
                          │  • navigates slate pages per manifest (§4)    │
                          │  • page.on("response") → match URL patterns   │
                          │  • validate payload vs manifest → normalize   │
                          │  • write raw payload → capture_audit (immut.) │
                          │  • write MarketLine rows → raw_capture (upsert)│
                          └───────────────┬──────────────────────────────┘
                                          │ (only egress: the two collections;
                                          │  NO bankroll / NO model / NO store creds)
                                          ▼
        ┌──────────────────────────────────────────────────────────────┐
        │ raw_capture  (latest normalized snapshots, keyed by line_id)  │
        │ capture_audit (append-only raw JSON, for replay + drift)      │
        └───────────────┬──────────────────────────────────────────────┘
                        │  read-only, freshness-gated
                        ▼
   DraftKingsSource(OddsSource)  ── in the ingestion process (microservice #1) ──
     fetch_slate / fetch_lines / fetch_results  read the freshest normalized rows
```

**Why this shape:**
- **Isolation (rule #6):** the browser — the most-attackable, ToS-exposed,
  crash-prone component — runs in its own container with *no* database or
  bankroll credentials. Its only egress is two collections. A compromised or
  wedged browser cannot touch money or corrupt the graph.
- **Microservice (rule #8):** `capture-worker` deploys, scales, and restarts
  independently of ingestion/orchestrator/settlement.
- **The adapter stays trivial** and identical in shape to the licensed-feed
  version, so swapping RPA → licensed feed later is a config change (§10).

---

## 2. `raw_capture` freshness gate (never serve stale as live)

`DraftKingsSource.fetch_lines` reads the newest normalized row per `line_id`
from `raw_capture` and applies a **staleness TTL** (`DK_EDGE_CAPTURE_TTL_SEC`):

- fresh (age ≤ TTL) → return the `MarketLine`.
- stale / missing → **omit** that line (do not fabricate) and increment a
  `stale_lines` counter; if the *whole slate* is stale → raise
  `CaptureStaleError` (fail closed, same posture as the current stub).

This makes "the browser died / got captcha-walled" a **loud** failure, never a
silent one that feeds ghost prices into the model.

---

## 3. Idempotency / scale / resume (rules #1, #2)

- **Idempotency (#1):** `MarketLine.finalize()` already sets
  `snapshot_hash = _hash(line_id, american_odds, point, ts)`. Capture writes to
  `raw_capture` are **upserts on `snapshot_hash`** → re-capturing the same tick,
  worker restart, or replay is a no-op, not a duplicate. Unchanged from the
  contract's existing guarantee.
- **Scale to 10k markets (#2):** one warm session covers the pages it can reach.
  Scale horizontally by **sharding the slate by league/sport** across N
  *stateless* workers, each loading a manifest slice and pulling pages from a
  `capture_queue`. Backpressure = queue depth; `raw_capture` is the buffer.
- **Resume (#2):** `capture_audit` is append-only immutable raw JSON. Any window
  is replayable through the normalizer offline (regression tests, manifest
  re-validation, post-incident forensics) with zero live browsing.

---

## 4. The mapping manifest — the anti-fabrication core (rule #5 no bandaids)

We must **not** hardcode DK endpoint URLs or JSON field paths from memory
(ground-or-research / NEVER-ASSUME). Instead the adapter is driven by a
**versioned, human-approved manifest** describing the *observed* structure:

```yaml
# config/dk_manifest.yaml   (produced by discovery §5, human-gated, checked in)
manifest_version: "<hash>"
observed_at: "<epoch>"          # provenance, not trusted config
match:
  slate_url_patterns:  ["<regex over the request URL that carried the slate>"]
  line_url_patterns:   ["<regex over the request URL that carried prices>"]
paths:                          # JSONPath from the payload to each field
  event_id:    "<jsonpath>"
  start_time:  "<jsonpath>"     # + parse rule → epoch seconds
  home / away: "<jsonpath>"
  market_type: "<jsonpath>"     # + value map → {"moneyline","spread","total",...}
  selection:   "<jsonpath>"     # + value map → {"home","away","over","under",...}
  american_odds:"<jsonpath>"
  point:       "<jsonpath|null>"
value_maps:
  sport:  { "<dk-code>": "basketball", ... }   # → sport-agnostic contract fields
  league: { "<dk-code>": "NBA", ... }
```

**Runtime rule:** the normalizer loads the manifest, extracts via JSONPath, and
**validates every row against the `MarketLine` pydantic contract**. Any payload
that does not match the manifest (missing path, unmappable value, type error) is
**dropped + logged as `drift`**, never coerced. If drift exceeds a threshold the
worker **circuit-breaks** and alerts — a signal that DK changed structure and the
manifest must be re-derived (§5), not a signal to guess.

The manifest turns "scraping" from brittle string-bashing into a **typed,
validated, versioned mapping with provenance** — which is what makes this
architecture-grade rather than a bandaid.

---

## 5. Discovery workflow — where the LLM legitimately lives (rule #4 LangGraph-first)

A **separate LangGraph** (`graph/discovery.py`), run occasionally (bootstrap +
on drift), that *produces the manifest*. This is genuine decompose→verify, not a
single LLM call:

```
 navigate ─▶ capture_candidates ─▶ infer_mapping ─▶ verify_mapping ─▶ human_gate ─▶ emit_manifest
 (browse    (record all XHR/     (LLM proposes    (replay proposed  (approve/     (write versioned
  slate)     fetch payloads +     JSONPaths for    mapping over N     reject the    manifest +
             the rendered DOM)    each contract    captured events;  candidate      confidence)
                                  field)           values must       manifest)
                                                   round-trip)
```

- **`infer_mapping`** is the only place an LLM reads content — and it reads the
  **JSON structure** (and *may* cross-check against a rendered screenshot: this
  is the sole, optional residual role for vision — comparing "what the page
  shows" vs "what the payload says" to pick the right field, **once**). It
  proposes JSONPaths; it does **not** produce odds.
- **`verify_mapping`** is deterministic and adversarial: apply the proposed
  mapping to K held-out captured payloads; the extracted `MarketLine`s must (a)
  pass contract validation and (b) match values independently parsed from the
  DOM. Mapping ships **only** if verification passes on N≥… events. This is the
  groundedness gate — the LLM's guess is never trusted, only its *verified* guess.
- **`human_gate`** promotes the candidate manifest (ToS/legal checkpoint too).

Net effect vs the vision idea: the model's involvement drops from **O(polls ×
numbers)** on the hot path to **O(1) per structure-change** on a cold, verified,
human-gated path. Determinism, cost, and auditability all improve.

---

## 6. Compliance & safety (rule #6) — RPA is a technical upgrade, NOT a legal one

Reaffirming `ARCHITECTURE.md §11`: DK has no public odds API; driving its UI
(by vision *or* RPA) is ToS/gambling-law exposed. RPA makes extraction reliable;
it does **not** make it sanctioned. Guardrails, all fail-closed:

- **Authorization gate.** `DK_EDGE_CAPTURE_AUTHORIZED` must be explicitly `true`
  (+ recorded acknowledgement). Unset → `DraftKingsSource` **raises**, exactly
  like today's stub. No accidental scraping.
- **Politeness / rate limiting.** Configurable min-interval + jitter, single
  session per shard, honor robots/anti-bot signals; a rate-limit or captcha
  response trips the **circuit breaker** → halt + alert, never retry-storm and
  never fabricate a fill.
- **Credential isolation.** Worker container holds no store/bankroll creds;
  only writes `raw_capture` + `capture_audit` (rule #6).
- **Kill switch.** Structure-drift / captcha / rate-limit / auth-expiry all →
  breaker open → ingestion sees stale buffer → `CaptureStaleError` → loop halts
  cleanly.
- **Interface parity = exit ramp.** Because `DraftKingsSource` obeys the same
  `OddsSource` ABC, moving to a **licensed odds feed** (the compliant production
  path) is a one-line `DK_EDGE_ODDS_SOURCE` change — no downstream edits.

---

## 7. Concrete interface fit (against the real contracts)

```python
# adapters/draftkings.py  (replaces the raising stub)
class DraftKingsSource(OddsSource):
    """Reads freshness-gated normalized rows the capture-worker wrote.
    Never browses inline; never fabricates. Raises if unauthorized or stale."""

    def __init__(self, docs, manifest, ttl_sec: float, authorized: bool):
        if not authorized:
            raise NotImplementedError(_NOT_WIRED)   # unchanged fail-closed posture
        ...

    def fetch_slate(self, now):
        # newest Event rows from raw_capture (status from event payload); omit stale
        ...
    def fetch_lines(self, event_ids, now):
        # newest MarketLine per line_id, age ≤ ttl; MarketLine(**row).finalize()
        # whole-slate stale → raise CaptureStaleError
        ...
    def fetch_results(self, event_ids, now):
        # ⚠️ odds pages are NOT a reliable results source. Final scores/winners
        # come from a SEPARATE scores feed, not inferred from the odds DOM.
        # Until a scores source is wired this returns {} (never guesses winners).
        ...
```

**Honest gap flagged:** `fetch_results` (used by settlement to grade tickets and
capture closing line) must be backed by a **results/scores source**, not scraped
off the odds UI. This design does **not** invent winners. Wire a scores adapter
(licensed, or a separate authorized capture) as a follow-on; until then it
returns `{}` and settlement simply has nothing to grade — fail-closed, not fake.

---

## 8. File / wiring plan

```
NEW  services/capture_worker.py        long-running Playwright loop → raw_capture/audit
NEW  adapters/dk_normalize.py          manifest-driven payload → MarketLine/Event (pure, unit-tested on capture_audit)
NEW  adapters/draftkings.py            (replace stub body per §7)
NEW  graph/discovery.py                LangGraph that emits config/dk_manifest.yaml (§5)
NEW  config/dk_manifest.yaml           versioned, human-approved mapping (starts absent → adapter raises)
EDIT config.py                         + capture_ttl_sec, capture_authorized, capture_shard, manifest_path
EDIT interfaces.py                     odds_source == "draftkings" → DraftKingsSource(docs, manifest, ...)
EDIT docker-compose.yml               + capture-worker service (own network, no store creds), Playwright image
EDIT requirements.txt                 + playwright ; jsonpath-ng ; (discovery-only) anthropic — extras, not core
```

Default `DK_EDGE_ODDS_SOURCE=mock` is unchanged; nothing above activates until a
manifest exists **and** `DK_EDGE_CAPTURE_AUTHORIZED=true`.

---

## 9. FMEA (fail-closed for every mode)

| Failure | Detection | Response |
|---|---|---|
| DK changes JSON structure | manifest validation drift ratio | breaker opens → alert → re-run discovery §5; runtime drops rows, never coerces |
| Captcha / anti-bot wall | non-JSON / challenge response | breaker opens → halt → alert; no retry-storm |
| Rate-limited (429) | HTTP status | back off + jitter; sustained → breaker |
| Session/auth expiry | empty/redirect payloads | re-warm once; fail → breaker → stale buffer → `CaptureStaleError` |
| Stale buffer (worker dead) | row age > TTL (§2) | omit line; whole-slate stale → raise; loop halts cleanly |
| Partial slate captured | fewer events than expected | proceed with captured subset (each still validated); log coverage gap, don't invent the rest |
| Unauthorized run | `CAPTURE_AUTHORIZED` unset | `DraftKingsSource` raises on construct |

---

## 10. Rollout

1. **Discovery** (§5) against an authorized target → produce + human-gate `dk_manifest.yaml`.
2. **Normalizer unit tests** replay `capture_audit` fixtures → assert exact `MarketLine`s (no live browsing in CI).
3. **Shadow capture:** run `capture-worker` writing `raw_capture` while the loop still uses `mock`; compare distributions for sanity.
4. **Cutover:** `DK_EDGE_ODDS_SOURCE=draftkings`, `paper` mode, TTL tight.
5. Wire a **scores source** for `fetch_results` (§7) before any settlement grading is trusted.
6. Licensed-feed swap remains a config change whenever preferred (§6).

*Vision status after rollout: absent from the runtime path; optional helper
inside discovery `infer_mapping` only, behind an extras dependency.*
