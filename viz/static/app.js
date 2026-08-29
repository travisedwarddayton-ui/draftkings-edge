'use strict';
const SVGNS = 'http://www.w3.org/2000/svg';
const $ = s => document.querySelector(s);
const fmt$ = v => '$' + Math.round(v).toLocaleString();
const el = (n, a = {}, kids = []) => {
  const e = document.createElementNS(SVGNS, n);
  for (const k in a) e.setAttribute(k, a[k]);
  for (const c of [].concat(kids)) e.appendChild(c);
  return e;
};

// ── layout: serpentine loop. top row L→R (7), bottom row R→L (6) ──
const NW = 126, NH = 50;
const TOP_Y = 104, BOT_Y = 312;
const TOP_X = [22, 160, 298, 436, 574, 712, 850];   // 7 nodes, even, no overlap
const BOT_X = [850, 684, 518, 352, 186, 22];          // 6 nodes R→L; capture_clv aligns under place_bets
let TOPO = null, POS = {}, EDGEEL = {};

// ── state ──
let TRACE = null, idx = 0, playing = false, timer = null, cometRAF = null;

async function boot() {
  TOPO = await (await fetch('/api/topology')).json();
  buildGraph();
  wireUI();
  run();   // auto-execute a default real run on load — the loop is alive immediately
}

function buildGraph() {
  const svg = $('#graph');
  svg.innerHTML = '';
  // defs: glow
  const defs = el('defs');
  const f = el('filter', { id: 'glow', x: '-60%', y: '-60%', width: '220%', height: '220%' });
  f.appendChild(el('feGaussianBlur', { stdDeviation: '4', result: 'b' }));
  const m = el('feMerge'); m.appendChild(el('feMergeNode', { in: 'b' })); m.appendChild(el('feMergeNode', { in: 'SourceGraphic' }));
  f.appendChild(m); defs.appendChild(f); svg.appendChild(defs);

  // positions
  const top = TOPO.spine.slice(0, 7), bot = TOPO.spine.slice(7);
  top.forEach((id, i) => POS[id] = { x: TOP_X[i], y: TOP_Y, cx: TOP_X[i] + NW / 2, cy: TOP_Y + NH / 2 });
  bot.forEach((id, i) => POS[id] = { x: BOT_X[i], y: BOT_Y, cx: BOT_X[i] + NW / 2, cy: BOT_Y + NH / 2 });

  // phase lane labels
  svg.appendChild(text(28, TOP_Y + 25, 'BUILD', 'phase-band-l', { fill: 'var(--build)', 'transform': `rotate(-90 28 ${TOP_Y + 25})` }));
  svg.appendChild(text(28, BOT_Y + 25, 'LEARN', 'phase-band-l', { fill: 'var(--learn)', 'transform': `rotate(-90 28 ${BOT_Y + 25})` }));

  // edges
  const eg = el('g'); svg.appendChild(eg);
  TOPO.edges.forEach(e => {
    const p = edgePath(e.from, e.to, e.kind);
    const base = el('path', { d: p, class: 'edge' + (e.kind === 'loop' ? ' loop' : '') });
    const flow = el('path', { d: p, class: 'edge flow', style: 'display:none' });
    eg.appendChild(base); eg.appendChild(flow);
    EDGEEL[e.from + '>' + e.to] = { base, flow, d: p };
  });
  // comet
  svg.appendChild(el('circle', { id: 'comet', class: 'comet', r: '0', cx: '0', cy: '0' }));

  // nodes
  const ng = el('g'); svg.appendChild(ng);
  TOPO.nodes.forEach(n => ng.appendChild(nodeEl(n)));
}

function nodeEl(n) {
  const p = POS[n.id];
  const g = el('g', { class: 'node dim', 'data-phase': n.phase, id: 'n-' + n.id });
  g.appendChild(el('rect', { class: 'node-box', x: p.x, y: p.y, width: NW, height: NH, rx: 11 }));
  g.appendChild(el('rect', { class: 'node-accent', x: p.x, y: p.y, width: 4, height: NH, rx: 2, fill: phaseColor(n.phase) }));
  g.appendChild(text(p.x + 14, p.y + 22, n.title, 'node-title'));
  g.appendChild(text(p.x + 14, p.y + 37, clip(n.role, 26), 'node-role'));
  if (n.gate) {
    g.appendChild(el('circle', { class: 'gate-ring', cx: p.x + NW - 15, cy: p.y + 15, r: 9 }));
    g.appendChild(text(p.x + NW - 19, p.y + 19, '⬦', 'gate-glyph'));
  }
  if (n.fanout) g.appendChild(text(p.x + NW - 26, p.y + 41, '⋔', 'gate-glyph'));
  g.style.cursor = 'pointer';
  g.addEventListener('click', () => { const j = lastStepOfNode(n.id); if (j >= 0) goto(j); else showNode(n.id); });
  return g;
}

function text(x, y, s, cls, attrs = {}) { const t = el('text', { x, y, class: cls, ...attrs }); t.textContent = s; return t; }
function clip(s, n) { return s.length > n ? s.slice(0, n - 1) + '…' : s; }
function phaseColor(p) { return ({ build: 'var(--build)', measure: 'var(--measure)', learn: 'var(--learn)', control: 'var(--control)' })[p]; }

function edgePath(from, to, kind) {
  const a = POS[from], b = POS[to];
  if (kind === 'loop') { // promote_gate(bottom-left) → tick(top-left): sweep left edge
    return `M ${a.x} ${a.cy} C ${a.x - 56} ${a.cy}, ${b.x - 56} ${b.cy}, ${b.x} ${b.cy}`;
  }
  if (from === 'place_bets') { // top-right → bottom-right (down connector)
    return `M ${a.cx} ${a.y + NH} C ${a.cx} ${a.y + NH + 60}, ${b.cx} ${b.y - 60}, ${b.cx} ${b.y}`;
  }
  if (a.y === b.y && b.x > a.x) return `M ${a.x + NW} ${a.cy} L ${b.x} ${b.cy}`;       // top, →
  if (a.y === b.y && b.x < a.x) return `M ${a.x} ${a.cy} L ${b.x + NW} ${b.cy}`;       // bottom, ←
  return `M ${a.cx} ${a.cy} L ${b.cx} ${b.cy}`;
}

// ── run the real graph ──
async function run() {
  const q = new URLSearchParams({
    cycles: $('#pCycles').value, events: $('#pEvents').value, sim_step: $('#pStep').value,
    min_edge: $('#pMinEdge').value, kelly: $('#pKelly').value,
    max_stake: $('#pMaxStake').value, stop_loss: $('#pStop').value,
  });
  const btn = $('#btnRun'); btn.disabled = true; btn.textContent = '◌ running…';
  pause();
  try {
    TRACE = await (await fetch('/api/run?' + q)).json();
  } catch (e) { toast('run failed: ' + e); btn.disabled = false; btn.textContent = '▷ Run'; return; }
  idx = 0;
  $('#scrubber').max = TRACE.steps.length - 1;
  $('#stepTot').textContent = TRACE.steps.length;
  btn.disabled = false; btn.textContent = '▷ Run';
  const s = TRACE.summary;
  toast(`real run · ${s.cycles} cycles · ${s.settled} settled bets · ${s.promotions} promotion${s.promotions === 1 ? '' : 's'} · champion ${s.champion}`);
  goto(0); play();
}

// ── player ──
function play() { if (!TRACE) return run(); playing = true; $('#btnPlay').textContent = '⏸'; loop(); }
function pause() { playing = false; $('#btnPlay').textContent = '▶'; clearTimeout(timer); }
function loop() {
  if (!playing) return;
  if (idx >= TRACE.steps.length - 1) { pause(); return; }
  goto(idx + 1);
  timer = setTimeout(loop, +$('#speed').value);
}
function goto(i) {
  if (!TRACE) return;
  idx = Math.max(0, Math.min(i, TRACE.steps.length - 1));
  const step = TRACE.steps[idx];
  $('#scrubber').value = idx;
  $('#scrubber').style.setProperty('--p', (idx / (TRACE.steps.length - 1) * 100) + '%');
  $('#stepNo').textContent = idx;
  renderActive(step);
  renderHud(step);
  renderInspector(step);
  renderCharts(idx);
}
function nextCycle() { if (!TRACE) return; for (let j = idx + 1; j < TRACE.steps.length; j++) if (TRACE.steps[j].node === 'tick') return goto(j); goto(TRACE.steps.length - 1); }
function prevCycle() { if (!TRACE) return; for (let j = idx - 1; j >= 0; j--) if (TRACE.steps[j].node === 'tick') return goto(j); goto(0); }
function lastStepOfNode(id) { if (!TRACE) return -1; for (let j = idx; j >= 0; j--) if (TRACE.steps[j].node === id) return j; return -1; }

// ── render: active node + flowing edge + comet ──
function renderActive(step) {
  document.querySelectorAll('.node').forEach(n => n.classList.remove('active'));
  Object.values(EDGEEL).forEach(e => e.flow.style.display = 'none');
  const node = $('#n-' + step.node);
  if (node) { node.classList.remove('dim'); node.classList.add('active'); }
  // light the edge that led INTO this node
  const prev = idx > 0 ? TRACE.steps[idx - 1].node : null;
  let key = prev ? prev + '>' + step.node : null;
  if (!EDGEEL[key]) key = null;
  if (key) {
    const e = EDGEEL[key];
    e.flow.style.display = '';
    e.flow.setAttribute('class', 'edge flow ' + step.phase);
    runComet(e.d, step.phase);
  } else { setComet(0); }
  // phase chips
  $('#phaseChip').dataset.phase = step.phase;
  $('#phaseChip').textContent = TOPO.phases[step.phase].label;
  $('#engineLog').innerHTML = `<b>c${step.cycle}</b> · ${escapeHtml(step.summary)}`;
}
function runComet(d, phase) {
  cancelAnimationFrame(cometRAF);
  const path = el('path', { d }); const L = path.getTotalLength();
  const c = $('#comet'); c.setAttribute('r', 4); c.setAttribute('fill', '#fff');
  const dur = 420, t0 = performance.now();
  (function frame(t) {
    const k = Math.min(1, (t - t0) / dur);
    const pt = path.getPointAtLength(k * L);
    c.setAttribute('cx', pt.x); c.setAttribute('cy', pt.y);
    c.setAttribute('opacity', 1 - k * 0.7);
    if (k < 1) cometRAF = requestAnimationFrame(frame); else c.setAttribute('r', 0);
  })(t0);
}
function setComet(r) { $('#comet').setAttribute('r', r); }

// ── render: hud scoreboard ──
function renderHud(step) {
  const sb = step.scoreboard;
  $('#hudCycle').textContent = step.cycle;
  $('#sBankroll').textContent = fmt$(sb.bankroll);
  const pnl = sb.pnl;
  const pe = $('#sPnl'); pe.textContent = (pnl >= 0 ? '+' : '') + fmt$(pnl) + ' P&L';
  pe.className = 'd ' + (pnl >= 0 ? 'pos' : 'neg');
  $('#sChamp').textContent = sb.champion;
  $('#sProm').textContent = sb.challengers + ' challengers';
  $('#sBets').textContent = sb.placed;
  $('#sSettled').textContent = sb.settled + ' settled · ' + sb.won + ' won';
  const cl = $('#sCLV'); cl.textContent = sb.clv_mean.toFixed(4);
  cl.className = 'v ' + (sb.clv_mean >= 0 ? 'pos' : 'neg');
  // log-loss & roi come from the latest measure step ≤ idx
  const m = latestMetrics(idx);
  $('#sLL').textContent = m ? m.log_loss.toFixed(4) : '—';
  const re = $('#sROI');
  if (m) { re.textContent = (m.roi >= 0 ? '+' : '') + (m.roi * 100).toFixed(1) + '%'; re.className = 'v ' + (m.roi >= 0 ? 'pos' : 'neg'); }
  else { re.textContent = '—'; re.className = 'v'; }
  $('#sHit').textContent = m ? (m.hit_rate * 100).toFixed(0) + '% hit' : '— hit';
}

// ── render: inspector ──
function renderInspector(step) {
  const cat = TOPO.nodes.find(n => n.id === step.node);
  $('#inspPhase').dataset.phase = step.phase;
  $('#inspPhase').textContent = TOPO.phases[step.phase].label;
  $('#inspTitle').textContent = cat.title;
  const b = $('#inspBadges'); b.innerHTML = '';
  if (cat.gate) b.appendChild(tag('GATE', 'gate'));
  if (cat.fanout) b.appendChild(tag('FAN-OUT', 'fanout'));
  if (cat.de) b.appendChild(tag('⟦DE⟧', 'de'));
  $('#inspIO').innerHTML = `<b>${escapeHtml(cat.reads)}</b><span class="arrow">→</span><b>${escapeHtml(cat.writes)}</b>`;
  $('#inspBlurb').innerHTML = escapeHtml(cat.blurb).replace(/⟦DE⟧/g, '<b>⟦DE⟧</b>');
  $('#inspArtifacts').innerHTML = renderArtifacts(step.node, step.artifacts);
}
function tag(s, c) { const e = document.createElement('span'); e.className = 'tag ' + c; e.textContent = s; return e; }

function renderArtifacts(node, a) {
  if (!a || Object.keys(a).length === 0) return `<div class="empty">no structured output — see engine log above</div>`;
  if (node === 'predict' || node === 'ingest') {
    const rows = a.sample || [];
    if (!rows.length) return kv(a);
    const cols = Object.keys(rows[0]);
    return `<div class="kv"><span>n&nbsp;<b>${a.n ?? a.lines}</b></span>${a.model ? `<span>model&nbsp;<b>${a.model}</b></span>` : ''}${a.events != null ? `<span>events&nbsp;<b>${a.events}</b></span>` : ''}</div>` + tableOf(cols, rows);
  }
  if (node === 'price_edges') {
    if (!a.top || !a.top.length) return `<div class="kv"><span>candidates&nbsp;<b>${a.n}</b></span></div><div class="empty">no +EV edges above min-edge this cycle</div>`;
    return `<div class="kv"><span>candidate edges&nbsp;<b>${a.n}</b></span></div>` + tableOf(Object.keys(a.top[0]), a.top, ['edge', 'ev', 'kelly']);
  }
  if (node === 'risk_gate') {
    const head = `<div class="kv"><span>approved&nbsp;<b>${a.approved}</b></span><span>rejected&nbsp;<b>${a.rejected}</b></span><span>staked&nbsp;<b>${fmt$(a.total_stake)}</b></span>${a.halt ? '<span style="color:var(--neg)"><b>STOP-LOSS HALT</b></span>' : ''}</div>`;
    return head + (a.sample && a.sample.length ? tableOf(Object.keys(a.sample[0]), a.sample) : '');
  }
  if (node === 'measure') {
    const bins = a.calibration_bins || []; delete a.calibration_bins;
    return kv(a) + (bins.length ? `<div class="empty" style="font-style:normal;color:var(--muted);margin-top:8px">reliability shown in side panel →</div>` : '');
  }
  if (node === 'calibrate') {
    if (a.challenger === null) return `<div class="empty">not enough settled data yet — champion retained</div>`;
    return kv(a);
  }
  return kv(a);
}
function kv(o) {
  const parts = Object.entries(o).map(([k, v]) => {
    let cls = ''; if (typeof v === 'number' && (k.includes('roi') || k === 'clv_mean' || k === 'pnl')) cls = v >= 0 ? 'pos' : 'neg';
    let val = (typeof v === 'number') ? (Number.isInteger(v) ? v : v.toFixed(4)) : (v === null ? '∅' : v);
    return `<span>${escapeHtml(k)}&nbsp;<b class="${cls}">${escapeHtml(String(val))}</b></span>`;
  });
  return `<div class="kv">${parts.join('')}</div>`;
}
function tableOf(cols, rows, signed = []) {
  let h = '<table><thead><tr>' + cols.map(c => `<th>${c}</th>`).join('') + '</tr></thead><tbody>';
  for (const r of rows) {
    h += '<tr>' + cols.map(c => {
      const v = r[c]; const num = typeof v === 'number';
      const cls = (num ? 'num ' : '') + (signed.includes(c) ? (v >= 0 ? 'pos' : 'neg') : '');
      return `<td class="${cls}">${escapeHtml(String(v))}</td>`;
    }).join('') + '</tr>';
  }
  return h + '</tbody></table>';
}

// ── charts ──
function measureSeries(upto) {
  const byCycle = new Map();
  for (let j = 0; j <= upto; j++) {
    const s = TRACE.steps[j];
    if (s.node === 'measure' && s.artifacts.n) byCycle.set(s.cycle, s.artifacts);
    if (s.node === 'measure' || s.node === 'tick') byCycle.set(s.cycle + '_bank', s.scoreboard ? s.scoreboard.bankroll : null);
  }
  return byCycle;
}
function latestMetrics(upto) {
  for (let j = upto; j >= 0; j--) { const s = TRACE.steps[j]; if (s.node === 'measure' && s.artifacts.n) return s.artifacts; }
  return null;
}
function renderCharts(upto) {
  const ll = [], br = [];
  let lastLL = null;
  for (let j = 0; j <= upto; j++) {
    const s = TRACE.steps[j];
    if (s.node === 'measure' && s.artifacts.n) { ll.push([s.cycle, s.artifacts.log_loss]); lastLL = s.artifacts; }
    if (s.node === 'tick' || s.node === 'measure') br.push([s.cycle, s.scoreboard.bankroll]);
  }
  lineChart('#chartLL', ll, { color: getCss('--build'), invert: false });
  lineChart('#chartBR', br, { color: getCss('--gold'), base: TRACE.params.bankroll });
  reliability('#chartCal', lastLL ? lastLL.calibration_bins : []);
}
function getCss(v) { return getComputedStyle(document.documentElement).getPropertyValue(v).trim(); }
function lineChart(sel, pts, opt) {
  const svg = $(sel); svg.innerHTML = '';
  const W = 320, H = opt.base != null ? 110 : 110, pad = 8;
  if (pts.length < 2) { svg.appendChild(text(W / 2 - 30, H / 2, 'awaiting data', 'node-role')); return; }
  const xs = pts.map(p => p[0]), ys = pts.map(p => p[1]);
  let ymin = Math.min(...ys), ymax = Math.max(...ys);
  if (opt.base != null) { ymin = Math.min(ymin, opt.base); ymax = Math.max(ymax, opt.base); }
  if (ymax - ymin < 1e-9) ymax = ymin + 1;
  const xmin = Math.min(...xs), xmax = Math.max(...xs);
  const X = x => pad + (x - xmin) / Math.max(1, xmax - xmin) * (W - 2 * pad);
  const Y = y => H - pad - (y - ymin) / (ymax - ymin) * (H - 2 * pad);
  // baseline (for bankroll = starting capital)
  if (opt.base != null) {
    const yb = Y(opt.base);
    svg.appendChild(el('line', { x1: pad, y1: yb, x2: W - pad, y2: yb, stroke: '#2a3756', 'stroke-dasharray': '3 4', 'stroke-width': 1 }));
  }
  const d = pts.map((p, i) => (i ? 'L' : 'M') + X(p[0]).toFixed(1) + ' ' + Y(p[1]).toFixed(1)).join(' ');
  // area
  const area = d + ` L ${X(xmax).toFixed(1)} ${H - pad} L ${X(xmin).toFixed(1)} ${H - pad} Z`;
  const gid = sel.slice(1) + '-grad';
  const defs = el('defs'); const lg = el('linearGradient', { id: gid, x1: 0, y1: 0, x2: 0, y2: 1 });
  lg.appendChild(el('stop', { offset: '0%', 'stop-color': opt.color, 'stop-opacity': .28 }));
  lg.appendChild(el('stop', { offset: '100%', 'stop-color': opt.color, 'stop-opacity': 0 }));
  defs.appendChild(lg); svg.appendChild(defs);
  svg.appendChild(el('path', { d: area, fill: `url(#${gid})` }));
  svg.appendChild(el('path', { d, fill: 'none', stroke: opt.color, 'stroke-width': 2, 'stroke-linejoin': 'round' }));
  const last = pts[pts.length - 1];
  svg.appendChild(el('circle', { cx: X(last[0]), cy: Y(last[1]), r: 3, fill: '#fff' }));
  svg.appendChild(text(W - 4, 12, fmtY(last[1], opt), 'node-role', { 'text-anchor': 'end', fill: opt.color }));
}
function fmtY(v, opt) { return opt.base != null ? '$' + Math.round(v).toLocaleString() : v.toFixed(3); }
function reliability(sel, bins) {
  const svg = $(sel); svg.innerHTML = '';
  const W = 320, H = 120, pad = 14;
  svg.appendChild(el('line', { x1: pad, y1: H - pad, x2: W - pad, y2: pad, stroke: '#2a3756', 'stroke-dasharray': '3 4', 'stroke-width': 1 })); // y=x ideal
  svg.appendChild(text(pad, H - 2, 'predicted →', 'node-role'));
  if (!bins || !bins.length) { svg.appendChild(text(W / 2 - 30, H / 2, 'awaiting data', 'node-role')); return; }
  const X = p => pad + p * (W - 2 * pad), Y = p => H - pad - p * (H - 2 * pad);
  const polyline = bins.map(b => X(b.pred).toFixed(1) + ',' + Y(b.obs).toFixed(1)).join(' ');
  svg.appendChild(el('polyline', { points: polyline, fill: 'none', stroke: getCss('--measure'), 'stroke-width': 2 }));
  bins.forEach(b => {
    const r = Math.max(2, Math.sqrt(b.n) * 0.7);
    svg.appendChild(el('circle', { cx: X(b.pred), cy: Y(b.obs), r, fill: getCss('--measure'), 'fill-opacity': .35, stroke: getCss('--measure') }));
  });
}

// ── ui wiring ──
function wireUI() {
  $('#btnRun').onclick = run;
  $('#btnPlay').onclick = () => playing ? pause() : play();
  $('#btnStepFwd').onclick = () => { pause(); goto(idx + 1); };
  $('#btnStepBack').onclick = () => { pause(); goto(idx - 1); };
  $('#btnNextCycle').onclick = () => { pause(); nextCycle(); };
  $('#btnPrevCycle').onclick = () => { pause(); prevCycle(); };
  $('#btnReset').onclick = () => { pause(); goto(0); };
  $('#scrubber').oninput = e => { pause(); goto(+e.target.value); };
  $('#paramsToggle').onclick = () => { const d = $('#paramsDrawer'); d.hidden = !d.hidden; };
  [['pMinEdge', 'oMinEdge', 3], ['pKelly', 'oKelly', 2], ['pMaxStake', 'oMaxStake', 3], ['pStop', 'oStop', 2]]
    .forEach(([i, o, dp]) => { const inp = $('#' + i); const out = $('#' + o); const upd = () => out.textContent = (+inp.value).toFixed(dp); inp.oninput = upd; upd(); });
  document.addEventListener('keydown', e => {
    if (e.target.tagName === 'INPUT' || e.target.tagName === 'SELECT') return;
    if (e.key === ' ') { e.preventDefault(); playing ? pause() : play(); }
    else if (e.key === 'ArrowRight') { pause(); goto(idx + 1); }
    else if (e.key === 'ArrowLeft') { pause(); goto(idx - 1); }
    else if (e.key === 'r') run();
  });
}
function showNode(id) { /* click on un-run node: just flash it */ const n = $('#n-' + id); if (n) { n.classList.add('pulse'); setTimeout(() => n.classList.remove('pulse'), 1200); } }

let toastTimer;
function toast(msg) { const t = $('#toast'); t.textContent = msg; t.hidden = false; clearTimeout(toastTimer); toastTimer = setTimeout(() => t.hidden = true, 4200); }
function escapeHtml(s) { return String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])); }

boot();
