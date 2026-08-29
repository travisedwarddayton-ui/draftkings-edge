# DraftKings Edge — interactive LangGraph viewer

A browser visualization of the **real** Build–Measure–Learn `StateGraph` so you
can *show how it works*. It is a presentation service, not a second engine: it
drives the actual `dk_edge` graph in memory mode and animates the genuine
execution.

```
viz/
  server.py          FastAPI: /api/topology, /api/run (drives the real graph)
  static/
    index.html       the single-page app
    styles.css       quant-control-room theme
    app.js           SVG graph builder + trace player (vanilla, no build step)
```

## Run

```bash
pip install -r requirements.txt          # adds fastapi + uvicorn
make viz                                  # → http://localhost:8017
# or:  DK_EDGE_STORE=memory PYTHONPATH=src python -m viz.server
```

No Docker / Mongo / FalkorDB needed — the viewer forces the in-memory stores.

## What you see

- **The topology** — every node of the real spine, grouped BUILD / MEASURE /
  LEARN, with the loop-back edge `promote_gate → tick`. Gates (`risk_gate`,
  `promote_gate`) carry a ◇ marker; `predict` is marked fan-out; `ingest` /
  `place_bets` carry the ⟦DE⟧ integration flag.
- **Live execution** — press **Run** (or just load the page; it auto-runs a
  default trace). The graph streams `graph.stream(stream_mode="updates")`: each
  node lights up as it actually executes, the traversed edge flows, and a comet
  rides the edge.
- **The node inspector** — for the active node: what it reads → writes, a
  description, and its **real output** (candidate edges, approved tickets,
  Platt `(a,b)`, holdout log-loss, promotion verdict, …). Nothing is faked.
- **The scoreboard + charts** — bankroll, champion version, log-loss, CLV, ROI,
  hit-rate, plus the log-loss-vs-cycle curve, the bankroll curve and a
  reliability (calibration) diagram — all from the streamed metrics.

## Controls

`Run` execute a fresh real trace · `▶/⏸` play · `◀ ▶` step a node · `⏪ ⏩`
jump a cycle · scrubber/`←/→`/`space` · speed selector · click a node to jump
to its last execution. **⚙ Parameters** changes the real knobs — cycles, slate
size, clock/cycle, **min edge**, **Kelly fraction**, **max stake %**,
**daily stop-loss** — applied on the next Run. Raise *min edge* and watch the
risk gate approve fewer bets; raise *Kelly* and watch it stake harder.

## Honesty

The mock source is clearly synthetic and deliberately *overconfident*, so the
LEARN phase has real miscalibration to correct — which is why you'll often see
**positive CLV and falling holdout log-loss while ROI is negative**: exactly the
project's thesis that CLV is the leading indicator and no alpha is assumed out
of the box. Default mode is paper; the viewer cannot place a real bet.
```
