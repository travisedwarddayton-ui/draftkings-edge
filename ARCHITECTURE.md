# DraftKings Edge — Agentic Build–Measure–Learn Betting Architecture

> An agentic system that continuously ingests DraftKings market data + sports
> context, prices its own probabilistic edge against the book, stakes under
> hard risk constraints, settles results, **measures** its own calibration and
> closing-line value, and **learns** by recalibrating and promoting models in a
> closed Build → Measure → Learn loop.
>
> Orchestrated with **LangGraph**. Graph/relationship state in **FalkorDB**.
> Documents, time-series, ledger and model registry in **MongoDB**.
> Real-time line movement drives re-evaluation.

---

## 0. Reading this document (for the data engineer)

This is the contract. The Python package in `src/dk_edge/` is a runnable
skeleton that implements every box in the diagrams with real, typed interfaces.
Where a boundary depends on a licensed/authorized data feed (the actual
DraftKings odds), the code exposes an **adapter interface** and ships a
**replay/mock implementation** so the whole loop runs end-to-end today. Those
boundaries are marked **`⟦DE⟧`** ("data engineer plugs in here") in this doc and
with `# ⟦DE⟧` comments in code. Nothing about the real feed is invented — see
§11 for exactly what must be sourced and why.

---

## 1. Problem framing

Sports betting against a single book (DraftKings) is a **forecasting +
sequential-decision** problem under uncertainty:

1. The book posts a price (odds) on a market. The price implies a probability,
   inflated by the **vig** (overround).
2. We hold our own probability estimate. When our estimate diverges from the
   book's *fair* (de-vigged) price by more than the vig plus a safety margin,
   that gap is an **edge** (positive expected value).
3. We stake a fraction of bankroll proportional to edge and confidence
   (fractional Kelly), subject to **hard risk limits**.
4. Outcomes are realized. We grade bets and — critically — capture the
   **closing line** (the market's final, sharpest price). Beating the closing
   line (positive **CLV**) is the leading indicator that an edge is real;
   profit is the lagging indicator.
5. We feed realized outcomes and CLV back to **recalibrate** the model and
   **promote** a challenger only when it provably beats the champion. Loop.

The agentic part: each cycle is a graph of decision nodes with gates, fan-out
over thousands of markets, and a self-improving learn phase — not a script that
"calls an LLM and prints picks."

> **Scope honesty.** This system finds and stakes *modeled* edge and proves it
> with CLV/calibration. It does **not** assume a winning model exists out of the
> box — the baseline is a defensible de-vig + shrinkage estimator, and the loop
> is the machine that *earns* an edge from data over time. No fabricated alpha.

---

## 2. The Build–Measure–Learn loop (core)

```
            ┌─────────────────────────────  CONTINUOUS LOOP  ─────────────────────────────┐
            │                                                                              │
            ▼                                                                              │
   ┌──────────────────┐      ┌──────────────────┐      ┌──────────────────┐               │
   │      BUILD        │      │     MEASURE       │      │      LEARN        │               │
   │ (generate edge)   │ ───▶ │ (grade reality)   │ ───▶ │ (refine & promote)│ ──────────────┘
   └──────────────────┘      └──────────────────┘      └──────────────────┘
   ingest realtime odds       capture closing line       recalibrate model (Platt)
   + context                  settle / grade bets         diagnose weak segments
   update FalkorDB graph       compute Brier / log-loss     train challenger
   model predicts P(true)      compute CLV / ROI / yield    CHAMPION/CHALLENGER gate
   price edge vs DK line       reliability (calibration)    promote iff provably better
   risk gate (Kelly + caps)    write metrics → Mongo        write model record → registry
   emit/stake tickets → ledger
```

- **Build** is hypothesis generation: "given the current market + context, here
  are the markets where our probability beats the book, here is the stake."
- **Measure** is the experiment result: did the line move our way (CLV), were
  our probabilities calibrated (Brier/log-loss), what was realized ROI.
- **Learn** is the refinement: recalibrate the probability mapping on settled
  data, diagnose which sports/markets/segments underperform, train a challenger
  model, and **only promote it through a gate** if it beats the champion
  out-of-sample on both log-loss and CLV. Otherwise the champion stays.

This is a genuine generate → evaluate → refine loop, idempotent and resumable
(see §7), not a one-shot pipeline.

---

## 3. Component / deployment view

```
                         ┌───────────────────────── realtime ──────────────────────────┐
                         │                                                              │
  ⟦DE⟧ DraftKings feed ──┤  Ingestion Service  ──▶  raw odds stream (line movement)     │
  ⟦DE⟧ context feeds  ───┘  (poll/websocket)        │                                   │
  (stats, injuries,                                  ▼                                   │
   weather, lineups)                          ┌─────────────┐                           │
                                              │  MongoDB     │  time-series odds,        │
                                              │  (documents) │  events, predictions,     │
                                              └─────────────┘  ledger, metrics, registry │
                                                     ▲                                   │
                                                     │                                   │
   Orchestrator Service  ── drives cycles ──▶  ┌──────────────────────────────┐          │
   (scheduler / daemon)                        │   LangGraph: Build-Measure-   │          │
                                               │   Learn StateGraph + checkpt   │◀─────────┘
                                               └──────────────────────────────┘
                                                     │            ▲
                                            entities │            │ correlation / feature joins
                                                     ▼            │
                                              ┌─────────────┐     │
                                              │  FalkorDB    │────┘
                                              │  (graph)     │  Sport→League→Event→Market→Selection,
                                              └─────────────┘  Team/Player relationships, correlations

   Settlement Service  ── on game-final ──▶  grades tickets, captures closing line → Mongo → triggers MEASURE
```

### Microservices (§ maps to architecture rule #8)
| Service | Responsibility | Scales on |
|---|---|---|
| **ingestion** | Poll/stream DK + context adapters, normalize, write raw time-series, emit "lines-updated" events | # of markets / poll frequency |
| **orchestrator** | Drive BML cycles (schedule + on realtime trigger), own the LangGraph runtime + checkpointer | # of concurrent leagues/bankrolls |
| **settlement** | Detect game-final, grade open tickets, capture closing line, compute CLV | # of open tickets |
| *(shared libs)* | `dk_edge.storage`, `dk_edge.models`, `dk_edge.measure`, `dk_edge.learn` | — |

Each service is a separate entrypoint (`python -m dk_edge.services.<name>`),
shares the typed contracts and storage clients, and is independently deployable
(separate container, separate scaling). They communicate **only** through the
data stores + a lightweight event channel — no in-process coupling.

---

## 4. Data contracts (`dk_edge/contracts.py`)

All cross-boundary data is a Pydantic v2 model. Sport-agnostic by design (rule:
no overfitting — NFL/NBA/soccer/tennis all flow through the same shapes; the
sport lives in a field, never in control flow).

| Contract | Key fields | Notes |
|---|---|---|
| `Event` | `event_id, sport, league, home, away, start_time, status` | one game/match |
| `MarketLine` | `line_id, event_id, market_type, selection, american_odds, decimal_odds, point, book, ts, snapshot_hash` | one priced selection at one instant; `snapshot_hash` = idempotency key |
| `Prediction` | `model_version, event_id, market_id, selection, prob, features_hash, ts` | model's fair probability |
| `EdgeQuote` | `selection_ref, model_prob, fair_prob, decimal_odds, edge, ev, kelly_fraction, stake` | scored opportunity |
| `BetTicket` | `ticket_id, legs[], stake, combined_odds, status, placed_at, taken_odds, closing_odds, clv, idempotency_key` | the ledger row; `status ∈ {PENDING,PLACED,WON,LOST,PUSH,VOID}` |
| `Settlement` | `ticket_id, outcome, pnl, graded_at` | result of a ticket |
| `CycleMetrics` | `cycle, n, brier, log_loss, roi, yield, clv_mean, hit_rate, calibration_bins, max_drawdown` | per-cycle scorecard |
| `ModelRecord` | `version, kind, params, trained_at, train_window, holdout_metrics, status` | registry row; `status ∈ {champion,challenger,retired}` |

Idempotency keys are content hashes (line snapshot, ticket intent) so re-running
any node is a no-op upsert — never a duplicate bet (rule #1).

---

## 5. Storage model

### 5.1 FalkorDB (graph) — relationships, correlation, feature joins
The graph answers questions that are awkward in documents: *"which open
selections are correlated?"*, *"what else touches this player/event?"*,
*"give me every market on tonight's slate for this league."*

```
(:Sport {name})-[:HAS_LEAGUE]->(:League {name})
(:League)-[:HAS_EVENT]->(:Event {event_id, start_time, status})
(:Team {team_id, name})-[:COMPETES_IN]->(:Event)
(:Player {player_id, name})-[:PLAYS_FOR]->(:Team)
(:Event)-[:HAS_MARKET]->(:Market {market_id, market_type})
(:Market)-[:HAS_SELECTION]->(:Selection {selection_id, name})
(:Player)-[:SUBJECT_OF]->(:Selection)        // player props
(:Selection)-[:CORRELATED_WITH {rho}]->(:Selection)
```

Primary uses:
- **Correlation guard** in the risk gate: two legs that share an `Event` or a
  `Player`, or are linked by `CORRELATED_WITH`, must not be stacked naively
  (correlated risk). The graph query returns the correlation neighborhood.
- **Entity resolution & joins**: stable IDs for teams/players across feeds so
  context (injuries, lineups) attaches to the right node.
- **Slate queries** for fan-out: "all markets for league L starting in window
  W" → the BUILD phase fans out predictions over the returned set.

### 5.2 MongoDB (documents + time-series) — history, ledger, registry
| Collection | Shape | Index | Purpose |
|---|---|---|---|
| `odds_ts` | `MarketLine` | time-series (`ts`, meta=`line_id`) | full line-movement history → CLV, features, replay |
| `events` | `Event` | `event_id` unique | slate of games |
| `predictions` | `Prediction` | `(model_version, event_id, ts)` | what the model said, when |
| `tickets` | `BetTicket` | `idempotency_key` unique | the bet ledger (source of truth for staking) |
| `settlements` | `Settlement` | `ticket_id` unique | graded outcomes |
| `metrics` | `CycleMetrics` | `cycle` | per-cycle scorecards (the "Measure") |
| `model_registry` | `ModelRecord` | `(kind, status)` | champion/challenger lineage |

`odds_ts` is a MongoDB **time-series collection** — this is the realtime
backbone: every line snapshot is appended, line movement is `$diff` over the
series, and the **closing line** is the last snapshot before `start_time`.

---

## 6. LangGraph topology (`dk_edge/graph/`)

One `StateGraph[BMLState]`. Nodes are pure-ish functions
`node(state, *, cfg, deps) -> partial_state`, bound to a config + resources via
`functools.partial` (house convention). Compiled with a checkpointer
(`thread_id = f"{bankroll_id}:{league}"`) so a cycle is resumable and isolated.

```
START
  └─▶ ingest           (BUILD)  pull realtime lines+context via adapters → odds_ts
  └─▶ build_graph       (BUILD)  upsert entities/edges into FalkorDB
  └─▶ predict           (BUILD)  fan-out: champion model → P(true) per market   [fan-out]
  └─▶ price_edges       (BUILD)  de-vig DK line, edge = model_prob − fair_prob, EV, Kelly
  └─▶ risk_gate         (BUILD)  ⟂ GATE: bankroll %, per-event exposure, correlation
                                  (FalkorDB), daily stop-loss → approve/trim/reject
  └─▶ place_bets        (BUILD)  idempotent write of approved tickets → ledger  ⟦DE⟧ exec
  └─▶ capture_clv       (MEASURE) attach closing line to settled-window tickets
  └─▶ settle            (MEASURE) grade finished events → settlements, pnl
  └─▶ measure           (MEASURE) Brier, log-loss, ROI, yield, CLV, calibration → metrics
  └─▶ diagnose          (LEARN)  segment performance; find under-calibrated slices
  └─▶ calibrate         (LEARN)  fit Platt/logistic recalibration on settled data → challenger
  └─▶ promote_gate      (LEARN)  ⟂ GATE: challenger vs champion on holdout log-loss + CLV
  └─▶ should_continue   (LOOP)   conditional edge → ingest (next cycle) | END
```

### Node responsibilities
| Node | Phase | Reads | Writes | Gate? |
|---|---|---|---|---|
| `ingest` | B | adapters | `odds_ts`, state.lines/events | |
| `build_graph` | B | state.events/lines | FalkorDB | |
| `predict` | B | champion model, features | `predictions`, state.predictions | fan-out |
| `price_edges` | B | predictions, lines | state.candidate_edges | |
| `risk_gate` | B | bankroll, exposure, FalkorDB corr | state.approved_tickets | **gate** |
| `place_bets` | B | approved | `tickets` (upsert by idem key) | ⟦DE⟧ |
| `capture_clv` | M | `odds_ts`, open tickets | ticket.closing_odds/clv | |
| `settle` | M | `events`, open tickets | `settlements` | |
| `measure` | M | predictions, settlements | `metrics`, state.metrics | |
| `diagnose` | L | `metrics`, `predictions` | state.diagnosis | |
| `calibrate` | L | settled history | challenger `ModelRecord` | |
| `promote_gate` | L | champion + challenger | `model_registry` (promote/keep) | **gate** |

The loop is bounded by `cfg.max_cycles` and a `state.halt` flag (e.g. daily
stop-loss tripped), and by LangGraph's `recursion_limit` as a backstop.

---

## 7. Cross-cutting guarantees (maps to the 8 hard architecture rules)

1. **Idempotency** — every write is an upsert keyed by a content hash
   (`snapshot_hash`, `idempotency_key`, `model_version`). Re-running a node or
   resuming mid-cycle never double-bets or double-counts. Checkpointer persists
   per-cycle state.
2. **Scalability to 10k** — `predict`/`price_edges` fan out over markets in
   batches (`cfg.batch_size`), adapters are async/bulk, Mongo writes are
   `bulk_write`, FalkorDB upserts are `UNWIND`-batched. A 10k-market slate is a
   sized batch job, not a loop of singletons.
3. **Modularity** — sources, stores, and models are all behind ABCs
   (`OddsSource`, `ContextSource`, `GraphStore`, `DocStore`, `ProbabilityModel`).
   Swap DraftKings replay → live, baseline model → ML model, with zero node
   changes.
4. **LangGraph-first** — all orchestration is the StateGraph. Helpers (de-vig,
   Kelly, Platt) are pure libs *called from nodes*; deliverables (tickets,
   metrics, model records) are produced **inside nodes**, never side scripts.
5. **No bandaids** — the model boundary is honest (§1, §11); no hardcoded picks,
   no green-theater "it printed something" success.
6. **Security / isolation** — all secrets via env (`.env`, never committed);
   per-bankroll `thread_id` isolation in the checkpointer; stores namespaced per
   environment; no PII; bet execution is a gated, audited, **opt-in** boundary.
7. **Operationalisation** — structured logging, per-cycle `CycleMetrics`
   scorecard, health endpoints per service, checkpoint-based resume, dry-run /
   paper-trading mode by default.
8. **Microservice** — ingestion / orchestrator / settlement are independently
   deployable containers over shared stores (§3).

---

## 8. Real-time data analysis

- **Ingestion** polls/streams DK at `cfg.poll_interval` (sub-minute for live
  markets) and appends every snapshot to the `odds_ts` time-series collection.
- A **line-movement** signal (`Δ implied prob` over a window) is both a feature
  and a **trigger**: a sharp move past a threshold emits a "re-evaluate event"
  that the orchestrator consumes to run an off-schedule BML cycle for the
  affected events (event-driven, not just polled).
- **Live (in-play) markets** use the same loop at higher frequency; the
  checkpointer + idempotency make rapid re-cycles safe.
- The **closing line** (last snapshot before `start_time`) is the measurement
  anchor for CLV — captured by the settlement service.

---

## 9. The learning mechanism (what actually improves)

The champion model maps features → fair probability through a calibrated
mapping. Each cycle the LEARN phase:

1. **Diagnose** — bucket settled bets by sport / market_type / odds-band /
   edge-band and compute per-bucket Brier + CLV. Surface miscalibrated slices.
2. **Recalibrate** — fit **Platt scaling** `p' = σ(a·logit(p) + b)` on the
   settled (prob, outcome) pairs (optionally per-segment). This produces a
   **challenger** `ModelRecord` — same features, better-calibrated mapping.
3. **Champion/Challenger gate** — evaluate challenger vs champion on a **held-out
   window** (the most recent N settled, never trained on). Promote **only if**
   challenger improves out-of-sample **log-loss** *and* does not worsen mean
   **CLV** beyond tolerance. Otherwise champion is retained and the challenger
   is recorded as `retired` (full lineage kept).

This is the "learn" that makes the system *continuously* improve from its own
measured reality — and refuses to regress. Heavier learners (gradient-boosted
feature models, per-market specialists) plug in behind the same
`ProbabilityModel` ABC and the same promotion gate. ⟦DE⟧

---

## 10. Running it

```bash
make up            # docker compose: falkordb + mongodb
cp .env.example .env
pip install -r requirements.txt
make seed          # load a synthetic replay slate (mock source)
make cycle         # run ONE Build-Measure-Learn cycle (paper mode)
make loop          # run the orchestrator daemon (continuous, paper mode)
```

Default mode is **paper trading** (`DK_EDGE_MODE=paper`): no real bets, full
loop, real metrics. Live execution requires `DK_EDGE_MODE=live` **and** a wired
`DraftKingsSource` + execution adapter (§11) — fails closed otherwise.

---

## 11. ⟦DE⟧ Integration boundaries — what must be sourced (no invention)

The skeleton runs today on a deterministic **replay/mock** source. To go live, a
data engineer wires these — and only these — boundaries. Nothing here is
guessed; each is flagged because the *real* values come from a feed we must be
authorized to use:

| Boundary | Interface | What's needed | Reality note |
|---|---|---|---|
| **DraftKings odds** | `adapters/draftkings.py :: DraftKingsSource` | live prices for events/markets/selections, polled/streamed | DraftKings has **no public, documented odds API**. Source via (a) a licensed sports-data/odds provider that includes DK lines, or (b) an explicitly authorized DK feed. Must comply with DK ToS and local law. Implementation is left as a stub that **raises** until wired — it will not silently fabricate prices. |
| **Context** | `adapters/base.py :: ContextSource` | injuries, lineups, weather, rest, pace, etc. | from a licensed stats provider; these are the model's real features. |
| **Bet execution** | `place_bets` node ⟦DE⟧ hook | placing/confirming a wager | only in `live` mode, behind an audited, rate-limited, opt-in adapter; default is paper (ledger-only). |
| **Real model features** | `models/*` | the features that actually beat the market | the baseline is a de-vig+shrinkage estimator; genuine alpha requires real features + a trained model behind `ProbabilityModel`. |

> **Compliance.** This is a decision-support and research system. Operating it
> against real money is subject to DraftKings' Terms of Service, jurisdictional
> gambling law, and responsible-gambling requirements. The live execution path
> is deliberately gated and disabled by default.

---

## 12. Data-engineer implementation checklist

- [ ] Provision FalkorDB + MongoDB (compose file provided); set `.env`.
- [ ] Implement `DraftKingsSource` against your authorized feed (replace stub).
- [ ] Implement `ContextSource` against your stats provider.
- [ ] Map real entity IDs (teams/players) into the FalkorDB upserts.
- [ ] Replace the baseline `ProbabilityModel` with your trained model; keep the
      Platt recalibration + promotion gate.
- [ ] Configure risk limits (`cfg`: bankroll, max stake %, exposure caps,
      stop-loss) per bankroll.
- [ ] Stand up the three services (ingestion / orchestrator / settlement) as
      containers; point at shared stores.
- [ ] Swap `MemorySaver` for the MongoDB LangGraph checkpointer in production.
- [ ] Wire the realtime line-movement trigger to the orchestrator.
- [ ] Keep `DK_EDGE_MODE=paper` until calibration + CLV are demonstrably
      positive on your data.
```
