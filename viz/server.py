"""DraftKings Edge — interactive LangGraph architecture viewer (presentation service).

This is NOT a second engine. It *drives the real* Build-Measure-Learn StateGraph
(`dk_edge.graph`) in memory mode and exposes:

  GET /                 the single-page interactive diagram
  GET /api/topology     the real graph topology (nodes/edges/phases) + node catalog
  GET /api/run          run N real cycles and return the genuine execution trace

Every number the front-end shows comes from a real node execution streamed out of
`graph.stream(..., stream_mode="updates")` — no fabricated data, no replayed canned
animation. Default mode is paper (the engine's default); nothing here can place a
real bet. Run with:  python -m viz.server   (or  make viz).
"""

from __future__ import annotations

import dataclasses
import json
import os
import tempfile
from pathlib import Path
from typing import Any

# in-memory stores so the viewer needs no Docker/infra
os.environ.setdefault("DK_EDGE_STORE", "memory")

import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from fastapi import FastAPI, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from dk_edge.adapters.mock_source import generate_replay_slate
from dk_edge.config import load_config
from dk_edge.graph.build_measure_learn import _SPINE, build_bml_graph
from dk_edge.interfaces import build_resources

STATIC = Path(__file__).resolve().parent / "static"

# ─────────────────────────────────────────────────────────────────────────────
# Node catalog — faithful to ARCHITECTURE.md §6 (the contract). Asserted against
# the real _SPINE at import so it can never silently drift from the actual graph.
# ─────────────────────────────────────────────────────────────────────────────
PHASE = {
    "tick": "control",
    "ingest": "build", "build_graph": "build", "predict": "build",
    "price_edges": "build", "risk_gate": "build", "place_bets": "build",
    "capture_clv": "measure", "settle": "measure", "measure": "measure",
    "diagnose": "learn", "calibrate": "learn", "promote_gate": "learn",
}

CATALOG: dict[str, dict[str, Any]] = {
    "tick": dict(title="tick", role="advance the loop clock", gate=False, fanout=False, de=False,
                 reads="cycle, now", writes="cycle, now",
                 blurb="Advances the cycle counter and the simulation clock. The single pivot "
                       "the Build→Measure→Learn loop returns to each iteration."),
    "ingest": dict(title="ingest", role="pull realtime lines + context", gate=False, fanout=False, de=True,
                   reads="OddsSource / ContextSource adapters", writes="odds_ts (time-series), state.lines/events",
                   blurb="Fetches the slate and every market line at `now`, appending each snapshot to "
                         "the odds time-series. ⟦DE⟧ the live DraftKings feed plugs in behind this adapter; "
                         "ships a clearly-synthetic replay source."),
    "build_graph": dict(title="build_graph", role="upsert entities into the graph", gate=False, fanout=False, de=False,
                        reads="state.events / state.lines", writes="FalkorDB graph",
                        blurb="Upserts Sport→League→Event→Market→Selection (and team/player) nodes + edges "
                              "into the relationship graph used later for the correlation guard."),
    "predict": dict(title="predict", role="champion model → P(true) per market", gate=False, fanout=True, de=False,
                    reads="champion model, features", writes="predictions, state.predictions",
                    blurb="Fans out the champion ProbabilityModel over every market in batches (scales to 10k). "
                          "Emits a calibrated fair probability per selection alongside the de-vigged book line."),
    "price_edges": dict(title="price_edges", role="edge = model − book, EV, Kelly", gate=False, fanout=False, de=False,
                        reads="predictions, lines", writes="state.candidate_edges",
                        blurb="De-vigs the DraftKings price to the book's fair probability, computes "
                              "edge = model_prob − fair_prob, expected value and the full-Kelly fraction. "
                              "Keeps only +EV candidates above the min-edge threshold."),
    "risk_gate": dict(title="risk_gate", role="GATE: Kelly + caps + correlation + stop-loss", gate=True, fanout=False, de=False,
                      reads="bankroll, exposure, FalkorDB correlations", writes="state.approved_tickets, tickets",
                      blurb="The staking gate. Sizes each bet at fractional-Kelly capped by max-stake-%, "
                            "enforces a per-event exposure cap, drops legs correlated with an already-taken "
                            "selection, and halts entirely if the daily stop-loss is tripped."),
    "place_bets": dict(title="place_bets", role="idempotent ledger write", gate=False, fanout=False, de=True,
                       reads="approved tickets", writes="tickets (upsert by idempotency key)",
                       blurb="Writes approved tickets to the ledger as an idempotent upsert — re-running never "
                             "double-bets. ⟦DE⟧ live execution is a gated, fail-closed boundary; default is paper."),
    "capture_clv": dict(title="capture_clv", role="attach the closing line → CLV", gate=False, fanout=False, de=False,
                        reads="odds_ts, open tickets", writes="ticket.closing_odds / clv",
                        blurb="Once a market has closed, finds the last price snapshot before kickoff (the "
                              "closing line) and records closing-line value — the leading indicator that an edge is real."),
    "settle": dict(title="settle", role="grade finished events", gate=False, fanout=False, de=False,
                   reads="events, open tickets", writes="settlements, ticket.pnl/status",
                   blurb="Detects final events, grades open tickets win/lose, and writes the realized P&L to "
                         "the ledger and settlements collection (deterministic, idempotent grading)."),
    "measure": dict(title="measure", role="Brier / log-loss / ROI / CLV", gate=False, fanout=False, de=False,
                    reads="predictions, settlements", writes="metrics (per-cycle scorecard)",
                    blurb="Scores the cycle: calibration (Brier, log-loss, reliability bins) over all resolved "
                          "predictions, plus ROI, yield, mean CLV, hit-rate and max drawdown → the scorecard."),
    "diagnose": dict(title="diagnose", role="find the worst-calibrated slice", gate=False, fanout=False, de=False,
                     reads="metrics, predictions", writes="state.diagnosis",
                     blurb="Buckets resolved predictions (e.g. favourite vs underdog band) and surfaces the "
                           "slice where the model is least calibrated — where learning should focus next."),
    "calibrate": dict(title="calibrate", role="fit Platt → challenger model", gate=False, fanout=False, de=False,
                      reads="settled history", writes="challenger ModelRecord",
                      blurb="Fits Platt scaling p' = σ(a·logit(p)+b) on settled (prob, outcome) pairs, holding out "
                            "the most-recent N. Produces a *challenger* model — same features, better-calibrated mapping."),
    "promote_gate": dict(title="promote_gate", role="GATE: champion vs challenger", gate=True, fanout=False, de=False,
                         reads="champion + challenger holdout", writes="model_registry (promote / keep)",
                         blurb="The learning gate. Promotes the challenger over the champion ONLY if it beats it "
                               "out-of-sample on log-loss by a margin without worsening CLV. Otherwise the champion "
                               "is retained and the challenger retired — the loop refuses to regress."),
}

assert set(CATALOG) == set(_SPINE), "node catalog drifted from the real graph spine!"

PHASE_META = {
    "control": dict(label="LOOP", color="#8a93a6"),
    "build":   dict(label="BUILD",   color="#27d3e0"),
    "measure": dict(label="MEASURE", color="#f2b53c"),
    "learn":   dict(label="LEARN",   color="#b07cf6"),
}


def topology() -> dict[str, Any]:
    nodes = []
    for i, name in enumerate(_SPINE):
        c = CATALOG[name]
        nodes.append({"id": name, "order": i, "phase": PHASE[name], **c})
    edges = [{"from": a, "to": b, "kind": "spine"} for a, b in zip(_SPINE, _SPINE[1:])]
    edges.append({"from": "promote_gate", "to": "tick", "kind": "loop"})  # the cycle
    return {"nodes": nodes, "edges": edges, "spine": _SPINE, "phases": PHASE_META}


# ─────────────────────────────────────────────────────────────────────────────
# Run the real graph and collect the genuine per-node execution trace.
# ─────────────────────────────────────────────────────────────────────────────
def _ledger_snapshot(deps, init_bankroll: float, bankroll_id: str) -> dict[str, Any]:
    """Real cumulative state read straight from the engine's ledger after a node."""
    tickets = deps.docs.find("tickets", {"bankroll_id": bankroll_id})
    settled = [t for t in tickets if t.get("status") in ("won", "lost")]
    placed = [t for t in tickets if t.get("status") in ("placed", "won", "lost")]
    pnl = sum(t.get("pnl", 0.0) for t in settled)
    clvs = [t["clv"] for t in settled if t.get("closing_odds")]
    reg = deps.docs.find("model_registry", {})
    champ = next((r for r in reg if r.get("status") == "champion"), None)
    return {
        "bankroll": round(init_bankroll + pnl, 2),
        "pnl": round(pnl, 2),
        "staked": round(sum(t.get("stake", 0.0) for t in placed), 2),
        "placed": len(placed),
        "open": sum(1 for t in tickets if t.get("status") == "placed"),
        "settled": len(settled),
        "won": sum(1 for t in settled if t.get("status") == "won"),
        "clv_mean": round(sum(clvs) / len(clvs), 4) if clvs else 0.0,
        "champion": champ.get("version") if champ else "champion-0",
        "challengers": sum(1 for r in reg if r.get("status") in ("challenger", "retired")),
    }


def _artifacts(node: str, partial: dict, cands_before: int) -> dict[str, Any]:
    """Real, node-specific output for the inspector. Read from the node's actual
    returned partial state (or its emitted log line) — never synthesized."""
    a: dict[str, Any] = {}
    if node == "tick":
        a = {"cycle": partial.get("cycle"), "clock": partial.get("now")}
    elif node == "ingest":
        lines = partial.get("lines", [])
        a = {"events": len(partial.get("events", [])), "lines": len(lines),
             "sample": [{"sel": l["selection"], "market": l["market_type"],
                         "american": l["american_odds"]} for l in lines[:6]]}
    elif node == "predict":
        preds = partial.get("predictions", [])
        a = {"n": len(preds), "model": preds[0]["model_version"] if preds else "—",
             "sample": [{"sel": p["selection"], "model_prob": round(p["prob"], 3),
                         "book_fair": round(p["fair_prob"], 3),
                         "edge": round(p["prob"] - p["fair_prob"], 3)} for p in preds[:6]]}
    elif node == "price_edges":
        cands = partial.get("candidate_edges", [])
        a = {"n": len(cands),
             "top": [{"sel": c["selection"], "odds": round(c["decimal_odds"], 2),
                      "edge": round(c["edge"], 3), "ev": round(c["ev"], 3),
                      "kelly": round(c["kelly_fraction"], 3)} for c in cands[:6]]}
    elif node == "risk_gate":
        tix = partial.get("approved_tickets", [])
        a = {"approved": len(tix), "rejected": max(0, cands_before - len(tix)),
             "total_stake": round(sum(t["stake"] for t in tix), 2),
             "halt": partial.get("halt", False),
             "sample": [{"sel": t["legs"][0]["selection"], "stake": t["stake"],
                         "odds": round(t["combined_odds"], 2)} for t in tix[:6]]}
    elif node == "measure":
        m = partial.get("metrics", {})
        a = {k: m.get(k) for k in ("n", "brier", "log_loss", "roi", "yield",
                                   "clv_mean", "hit_rate", "max_drawdown")}
        a["calibration_bins"] = m.get("calibration_bins", [])
    elif node == "diagnose":
        a = partial.get("diagnosis", {})
    elif node == "calibrate":
        ch = partial.get("challenger")
        if ch:
            rec, params = ch["record"], ch["record"]["params"]
            a = {"version": rec["version"], "a": round(params["a"], 4), "b": round(params["b"], 4),
                 "train_window": rec["train_window"],
                 "champ_logloss": round(ch["champ_holdout"]["log_loss"], 4),
                 "chal_logloss": round(ch["chal_holdout"]["log_loss"], 4)}
        else:
            a = {"challenger": None}
    elif node == "promote_gate":
        a = partial.get("promotion", {})
    return a


def run_trace(cycles: int, events: int, sim_step: float, min_edge: float,
              kelly: float, max_stake: float, stop_loss: float) -> dict[str, Any]:
    base = load_config()
    cfg = dataclasses.replace(
        base, max_cycles=cycles, min_edge=min_edge, kelly_fraction=kelly,
        max_stake_pct=max_stake, daily_stop_loss_pct=stop_loss,
        holdout_n=min(base.holdout_n, max(20, events // 4)),
    )
    # synthetic replay slate written to a private temp file (the real MockOddsSource)
    slate = generate_replay_slate(n_events=events)
    tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    json.dump(slate, tmp); tmp.close()
    cfg = dataclasses.replace(cfg, replay_path=tmp.name)

    deps = build_resources(cfg)
    graph = build_bml_graph(cfg, deps)
    now0 = min(e.start_time for e in deps.odds.fetch_slate(0.0)) - 1.0
    init = {"run_id": "viz", "bankroll_id": cfg.bankroll_id, "cycle": 0, "now": now0,
            "sim_step": sim_step, "bankroll": cfg.bankroll, "max_cycles": cycles, "log": []}
    conf = {"configurable": {"thread_id": cfg.bankroll_id},
            "recursion_limit": cycles * 16 + 20}

    steps: list[dict[str, Any]] = []
    cycle = 0
    last_cands = 0
    promotions = 0
    try:
        for upd in graph.stream(init, conf, stream_mode="updates"):
            (node, partial), = upd.items()
            if node == "tick":
                cycle = partial.get("cycle", cycle)
            if node == "price_edges":
                last_cands = len(partial.get("candidate_edges", []))
            art = _artifacts(node, partial, last_cands)
            if node == "promote_gate" and art.get("promoted"):
                promotions += 1
            log = partial.get("log", [])
            summary = log[-1] if log else CATALOG[node]["role"]
            steps.append({
                "i": len(steps), "cycle": cycle, "node": node, "phase": PHASE[node],
                "summary": summary, "artifacts": art,
                "scoreboard": _ledger_snapshot(deps, cfg.bankroll, cfg.bankroll_id),
            })
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass

    final = steps[-1]["scoreboard"] if steps else {}
    return {
        "params": {"cycles": cycles, "events": events, "sim_step": sim_step,
                   "min_edge": min_edge, "kelly": kelly, "max_stake": max_stake,
                   "stop_loss": stop_loss, "bankroll": cfg.bankroll},
        "steps": steps,
        "summary": {**final, "cycles": cycle, "promotions": promotions, "n_steps": len(steps)},
    }


# ─────────────────────────────────────────────────────────────────────────────
app = FastAPI(title="DraftKings Edge — LangGraph viewer")


@app.get("/api/topology")
def api_topology():
    return JSONResponse(topology())


@app.get("/api/run")
def api_run(
    cycles: int = Query(80, ge=1, le=400),
    events: int = Query(160, ge=4, le=600),
    sim_step: float = Query(7200.0, ge=600.0, le=86400.0),
    min_edge: float = Query(0.02, ge=0.0, le=0.2),
    kelly: float = Query(0.25, ge=0.01, le=1.0),
    max_stake: float = Query(0.02, ge=0.001, le=0.25),
    stop_loss: float = Query(0.10, ge=0.01, le=1.0),
):
    return JSONResponse(run_trace(cycles, events, sim_step, min_edge, kelly, max_stake, stop_loss))


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")


if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("DK_EDGE_VIZ_PORT", "8017"))
    print(f"\n  DraftKings Edge — LangGraph viewer →  http://localhost:{port}\n")
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="warning")
