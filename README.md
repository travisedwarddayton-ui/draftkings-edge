# DraftKings Edge

Agentic **Build–Measure–Learn** sports-betting engine for DraftKings markets.
Orchestrated with **LangGraph**, relationships in **FalkorDB**, documents /
time-series / ledger / model-registry in **MongoDB**, with real-time line
ingestion and a continuously self-recalibrating model behind a
champion/challenger promotion gate.

> Read **[ARCHITECTURE.md](ARCHITECTURE.md)** first — it is the contract the
> implementation follows and the data-engineer handoff (§11–§12).

## What it does, in one loop
**Build** — ingest realtime DK lines + context → update the FalkorDB graph →
model predicts true probabilities → price the edge vs the book → stake under
hard risk limits (Kelly + exposure caps + correlation guard) → write tickets.
**Measure** — capture closing-line value, grade results, score calibration
(Brier / log-loss), ROI and CLV → write a per-cycle scorecard.
**Learn** — diagnose weak segments, recalibrate (Platt) into a *challenger*, and
promote it over the champion **only if** it provably beats it out-of-sample.
Then loop.

## Run it (infra-free smoke test)
```bash
pip install -r requirements.txt
export DK_EDGE_STORE=memory          # in-memory stores, no Docker needed
export PYTHONPATH=src
python -m dk_edge.cli seed 200       # synthetic replay slate
python -m dk_edge.cli cycle 20       # run 20 Build-Measure-Learn cycles
```

## Run it (with real stores)
```bash
make up                              # FalkorDB + MongoDB via docker compose
cp .env.example .env
pip install -r requirements.txt
export PYTHONPATH=src
make seed && make cycle              # one cycle against real stores
make loop                            # orchestrator daemon (set DK_EDGE_MAX_CYCLES)
```

## Layout
```
ARCHITECTURE.md            the design + data-engineer handoff
src/dk_edge/
  contracts.py             typed, sport-agnostic data contracts
  config.py                env-driven config (risk limits, learning params)
  interfaces.py            Resources factory (adapters + stores wiring)
  adapters/                OddsSource/ContextSource — mock (ships) + DraftKings stub ⟦DE⟧
  storage/                 DocStore (Mongo) + GraphStore (Falkor), each w/ in-memory variant
  models/                  ProbabilityModel ABC + de-vig/Kelly math + learnable baseline
  measure/                 Brier, log-loss, calibration, CLV, ROI, drawdown
  learn/                   Platt recalibration + champion/challenger registry & gate
  graph/                   BMLState + nodes + the StateGraph (the loop)
  services/                ingestion · orchestrator · settlement (microservices)
  cli.py                   seed / cycle
```

## Status & honesty
- Default mode is **paper** (no real bets). Live execution is gated and disabled
  until a DraftKings feed + execution adapter are wired (ARCHITECTURE §11).
- The mock source is **clearly synthetic** and does not represent real DK prices.
- The baseline model is a defensible de-vig + recalibration estimator; genuine
  alpha requires real features behind the `ProbabilityModel` interface. No
  fabricated edge is claimed.
- Operating against real money is subject to DraftKings' ToS, gambling law, and
  responsible-gambling requirements.
```
