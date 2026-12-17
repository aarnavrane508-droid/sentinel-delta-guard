/* Sentinel UI. Vanilla JS, no build step. Every number shown comes from the API. */
"use strict";

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (n, d = 2) => (n === null || n === undefined || Number.isNaN(n)) ? "—" : Number(n).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
const usd = (n, d = 0) => (n === null || n === undefined) ? "—" : (n < 0 ? "−$" : "$") + fmt(Math.abs(n), d);
const pct = (n, d = 1) => (n === null || n === undefined) ? "—" : (n > 0 ? "+" : "") + fmt(n, d) + "%";
const GLYPH = { ALLOW: "✓", RESIZE: "!", BLOCK: "✕", HEDGE: "◆", HOLD: "✓", NONE: "–" };
const ST = { pass: "✓", warn: "!", fail: "✕", info: "i" };
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();

const state = {
  symbol: "BTCUSD", strategy: "ema_21_55", side: "buy", mode: "full", scenario: "live", vol: 1.0, lang: "en",
  status: null, decision: null, contract: null, scenarios: [], plan: null, charts: {}, lastExplain: null,
};

class ApiError extends Error { constructor(code, message, status, detail) { super(message); this.code = code; this.status = status; this.detail = detail; } }

async function api(path, body) {
  let r;
  try {
    r = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  } catch (e) {
    setBanner("Cannot reach the Sentinel server. Orders fail closed: nothing is sent while offline.");
    throw new ApiError("OFFLINE", "Network error: the Sentinel server is unreachable.", 0);
  }
  let data = null;
  try { data = await r.json(); } catch (e) { /* non-JSON */ }
  if (!r.ok) {
    const er = (data && data.error) || {};
    throw new ApiError(er.code || "HTTP_" + r.status, er.message || "Request failed (" + r.status + ")", r.status, er.detail);
  }
  return data;
}

function setBanner(msg, kind = "err") {
  const b = $("#banner");
  if (!msg) { b.classList.add("hidden"); return; }
  b.textContent = msg; b.className = "banner" + (kind === "warn" ? " warn" : "");
}
function errBox(e, what) {
  return `<div class="err-box"><b>${esc(what)}:</b> ${esc(e.message)} <span class="mono muted">[${esc(e.code)}]</span></div>`;
}
function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

/* ── tooltip for glossary terms ─────────────────────── */
function initTips() {
  const tip = $("#tip");
  const show = (el) => {
    tip.textContent = el.dataset.tip; tip.hidden = false;
    const r = el.getBoundingClientRect();
    const w = Math.min(300, window.innerWidth - 16);
    tip.style.maxWidth = w + "px";
    const left = Math.max(8, Math.min(r.left, window.innerWidth - w - 8));
    tip.style.left = left + "px";
    tip.style.top = (r.bottom + 8 + tip.offsetHeight > window.innerHeight ? r.top - tip.offsetHeight - 8 : r.bottom + 8) + "px";
  };
  const hide = () => { tip.hidden = true; };
  document.addEventListener("mouseover", (e) => { const t = e.target.closest(".term"); if (t) show(t); });
  document.addEventListener("mouseout", (e) => { if (e.target.closest(".term")) hide(); });
  document.addEventListener("focusin", (e) => { const t = e.target.closest(".term"); if (t) show(t); });
  document.addEventListener("focusout", hide);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") hide(); });
}

/* ── segmented controls ─────────────────────────────── */
function bindSeg(container, attr, onChange) {
  container.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-" + attr + "]");
    if (!b) return;
    $$("button", container).forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-pressed", x === b ? "true" : "false"); });
    onChange(b.dataset[attr]);
  });
}


/* ── motion helpers (all driven by real data) ───────────────────────────────── */
const reduceMotion = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
function flash(el, dir) {
  // A colour change is not motion: price flashes stay on even with "reduce motion" (they are live data).
  if (!el || !dir) return;
  el.classList.remove("flash-up", "flash-down"); void el.offsetWidth;
  el.classList.add(dir > 0 ? "flash-up" : "flash-down");
  clearTimeout(el._ft); el._ft = setTimeout(() => el.classList.remove("flash-up", "flash-down"), 900);
}
function tweenPrice(el, to, sym) {
  const dp = to < 100 ? 3 : 1, from = el._v, sameSym = el._sym === sym;
  el._v = to; el._sym = sym;
  if (from !== undefined && sameSym && from !== to) flash(el, to - from);
  if (from === undefined || !sameSym || reduceMotion) { el.textContent = "$" + fmt(to, dp); return; }
  const t0 = performance.now(), dur = 600;
  const step = (t) => { const k = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - k, 3);
    el.textContent = "$" + fmt(from + (to - from) * e, dp); if (k < 1) requestAnimationFrame(step); };
  requestAnimationFrame(step);
}
/** Count numbers up: elements carry data-count (target), data-from (start), data-fmt (formatter key). */
const COUNT_FMT = { pct1: (v) => fmt(v, 1) + "%", q1: (v) => fmt(v, 1) + " q", usd0: (v) => usd(v), usd2: (v) => usd(v, 2), int: (v) => fmt(v, 0) };
function runCounts(root) {
  $$("[data-count]", root).forEach((el) => {
    const to = parseFloat(el.dataset.count), from = parseFloat(el.dataset.from || "0"), f = COUNT_FMT[el.dataset.fmt] || ((v) => fmt(v, 1));
    if (reduceMotion || !Number.isFinite(to)) { el.textContent = f(to); return; }
    const t0 = performance.now(), dur = 800;
    const step = (t) => { const k = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - k, 3); el.textContent = f(from + (to - from) * e); if (k < 1) requestAnimationFrame(step); };
    requestAnimationFrame(step);
  });
}
const lastCount = {};
function cu(key, value, fmtKey) {
  const from = lastCount[key] ?? 0; lastCount[key] = value;
  return `<span data-count="${value}" data-from="${from}" data-fmt="${fmtKey}">${(COUNT_FMT[fmtKey] || String)(from)}</span>`;
}
function initReveal() {
  const cards = $$("main > section.card");
  if (reduceMotion || !("IntersectionObserver" in window)) return;
  cards.forEach((c) => c.classList.add("reveal"));
  const io = new IntersectionObserver((ents) => ents.forEach((en) => { if (en.isIntersecting) { en.target.classList.add("in"); io.unobserve(en.target); } }),
    { rootMargin: "0px 0px -8% 0px" });
  cards.forEach((c) => io.observe(c));
}

/* ── live ticker: every Delta India perpetual ──────────────────────────────── */
const tickerEls = {};
function priceDp(p) { return p >= 1000 ? 1 : p >= 1 ? 2 : p >= 0.01 ? 4 : 6; }
async function loadTicker() {
  let d;
  try { d = await api("/api/v1/tickers"); } catch (e) { return; }
  const track = $("#tickerTrack");
  if (!d.tickers.length) return;
  if (!track.dataset.built) {
    const item = (t) => `<span class="ticker-item" data-s="${esc(t.symbol)}" title="${esc(t.name)} · 24h volume ${usd(t.volume_24h_usd)}"><b>${esc(t.symbol.replace(/USD$/, ""))}</b><span class="px">${fmt(t.price, priceDp(t.price))}</span><span class="ch ${t.change_24h_pct >= 0 ? "up" : "down"}">${pct(t.change_24h_pct, 2)}</span></span>`;
    const html = d.tickers.map(item).join("");
    track.innerHTML = html + html.replace(/class="ticker-item"/g, 'class="ticker-item" aria-hidden="true"');
    track.dataset.built = "1";
    $$(".ticker-item", track).forEach((el) => { (tickerEls[el.dataset.s] = tickerEls[el.dataset.s] || []).push(el); });
    // Constant ~20 px/s whatever the content width. Measured whenever the ticker is visible and its width
    // changes: on the landing page it is hidden (width 0), so measuring once at build time made it race.
    const setSpeed = () => { const half = track.scrollWidth / 2; if (half > 0) track.style.setProperty("--tick-dur", (half / 20).toFixed(0) + "s"); };
    new ResizeObserver(setSpeed).observe(track);
    setSpeed();
    $(".ticker").setAttribute("aria-label", `Live prices of ${d.count} Delta India perpetuals, updated every 5 seconds`);
    renderMovers(d.tickers); state.tickersData = d.tickers;
    return;
  }
  renderMovers(d.tickers); state.tickersData = d.tickers;
  if (document.body.classList.contains("is-landing")) renderMosaic(d.tickers);
  d.tickers.forEach((t) => (tickerEls[t.symbol] || []).forEach((el) => {
    const px = el.querySelector(".px"), ch = el.querySelector(".ch");
    const prev = el._p; el._p = t.price;
    px.textContent = fmt(t.price, priceDp(t.price));
    if (prev !== undefined && prev !== t.price) flash(px, t.price - prev);
    ch.textContent = pct(t.change_24h_pct, 2); ch.className = "ch " + (t.change_24h_pct >= 0 ? "up" : "down");
  }));
}

/* ── status / freshness ─────────────────────────────── */
async function loadStatus() {
  try {
    const s = await api("/api/v1/status");
    state.status = s;
    $("#envPill").textContent = (s.order_env === "testnet" ? "TESTNET" : "PRODUCTION") + " orders · LIVE data";
    $("#cfgVer").textContent = "engine config " + s.config_version;
    const kill = s.controls.kill_switch;
    const kb = $("#killBtn");
    kb.setAttribute("aria-pressed", kill ? "true" : "false");
    kb.textContent = "Kill switch: " + (kill ? "ON" : "off");
    if (!state.strategiesLoaded) {
      const sel = $("#strategy");
      sel.innerHTML = Object.entries(s.strategies).map(([k, v]) => `<option value="${esc(k)}">${esc(v)}</option>`).join("");
      sel.value = state.strategy; state.strategiesLoaded = true;
      renderTemplate();
    }
    const acc = s.account_access || { ok: true };
    state.accountOk = acc.ok;
    if (!s.ready && s.warm_error) setBanner("Could not load Delta history: " + s.warm_error + ". Decisions fail closed until data is available.");
    else if (!acc.ok && acc.code === "ip_not_whitelisted_for_api_key") setBanner(acc.message, "warn");
    else if (kill) setBanner("Kill switch is ON: every new order is blocked. Reduce-only hedges are still allowed.", "warn");
    else setBanner(null);
    return s;
  } catch (e) { return null; }
}

function setFresh(ageS, ok = true) {
  const p = $("#freshPill");
  if (!ok) { p.className = "pill fresh err"; p.textContent = "live data unavailable"; return; }
  const stale = ageS > 30;
  p.className = "pill fresh " + (stale ? "stale" : "ok");
  p.textContent = (stale ? "stale · " : "live · ") + "data " + Math.round(ageS) + "s old";
}

/* ── market strip ───────────────────────────────────── */
async function loadMarket() {
  try {
    const m = await api("/api/v1/market/" + state.symbol);
    const dd = $$("#mStats dd");
    dd.forEach((d) => d.classList.remove("skel"));
    if (!state.live.lastTrade || dd[0]._sym !== m.symbol) tweenPrice(dd[0], m.mark_price, m.symbol);
    dd[1].textContent = pct(m.change_24h_pct, 2);
    dd[1].className = m.change_24h_pct >= 0 ? "up" : "down";
    dd[1].setAttribute("aria-label", "24 hour change " + pct(m.change_24h_pct, 2));
    dd[2].textContent = m.regime.label;
    dd[3].textContent = m.funding_rate_pct_8h === null ? "—" : (m.funding_rate_pct_8h >= 0 ? "+" : "") + fmt(m.funding_rate_pct_8h, 4) + "%";
    const name = state.status && state.status.symbols ? state.status.symbols[state.symbol] : "";
    $("#qSym").textContent = state.symbol;
    $("#qName").textContent = (name ? name + " · " : "") + "Delta Exchange India";
    setFresh(m.data_age_s, true);
    state.market = m;
    drawMini(m.candles);
    updateWatchRow(m);
  } catch (e) {
    setFresh(0, false);
  }
}

function updateWatchRow(m) {
  const row = $(`#symTabs button[data-sym="${m.symbol}"]`);
  if (!row) return;
  row.querySelector('[data-w="px"]').textContent = fmt(m.mark_price, m.mark_price < 100 ? 3 : 1);
  const chg = row.querySelector('[data-w="chg"]');
  chg.textContent = pct(m.change_24h_pct, 2);
  chg.className = "w-chg mono " + (m.change_24h_pct >= 0 ? "up" : "down");
  const pts = m.candles.slice(-24).map((c) => c.close).concat([m.mark_price]);   // last 24h, ends at the live mark
  const lo = Math.min(...pts), hi = Math.max(...pts), span = hi - lo || 1;
  const d = pts.map((v, i) => `${i ? "L" : "M"}${(i / (pts.length - 1) * 64).toFixed(1)},${(22 - (v - lo) / span * 20).toFixed(1)}`).join("");
  const svg = row.querySelector(".w-spark");
  svg.querySelector("path").setAttribute("d", d);
  svg.setAttribute("class", "w-spark " + (pts[pts.length - 1] >= pts[0] ? "up" : "down"));
}

async function loadWatch() {
  const others = Object.keys((state.status && state.status.symbols) || { BTCUSD: 1, ETHUSD: 1 }).filter((x) => x !== state.symbol);
  for (const sym of others) {
    try { updateWatchRow(await api("/api/v1/market/" + sym)); } catch (e) { /* keep last */ }
  }
}

state.chartType = "candles";
function chartColors() { return { up: hexOf("--allow"), down: hexOf("--block"), text: css("--muted"), grid: css("--sep") }; }
function makeMainChart() {
  const el = $("#miniChart");
  if (!window.LightweightCharts) return null;
  const c = chartColors();
  const chart = LightweightCharts.createChart(el, { height: el.clientHeight || 360,
    layout: { background: { color: "transparent" }, textColor: c.text, fontFamily: "-apple-system, BlinkMacSystemFont, 'SF Pro Text', Inter, system-ui, sans-serif", fontSize: 11.5 },
    grid: { vertLines: { visible: false }, horzLines: { color: c.grid, style: 1 } },
    rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.08, bottom: 0.06 } },
    timeScale: { borderVisible: false, timeVisible: false, rightOffset: 4, barSpacing: 7,
      tickMarkFormatter: (t) => { const d = new Date(t * 1000); return d.getUTCHours() === 0 ? d.toLocaleDateString([], { month: "short", day: "numeric", timeZone: "UTC" }) : ""; } },
    crosshair: { mode: 0, vertLine: { color: c.grid, labelBackgroundColor: "#2C2C2E" }, horzLine: { color: c.grid, labelBackgroundColor: "#2C2C2E" } },
    // Trading-platform controls: wheel / pinch zooms around the cursor, drag pans, drag an axis to stretch it,
    // double-click an axis to reset. Page scroll still works outside the chart.
    handleScroll: { mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
    handleScale: { mouseWheel: true, pinch: true, axisPressedMouseMove: { time: true, price: true }, axisDoubleClickReset: { time: true, price: true } },
    kineticScroll: { mouse: false, touch: true } });
  el.addEventListener("dblclick", () => { chart.timeScale().fitContent(); chart.priceScale("right").applyOptions({ autoScale: true }); });
  // Move left / right: arrow keys when the chart has focus, and the ‹ › Latest buttons.
  el.tabIndex = 0;
  el.setAttribute("aria-keyshortcuts", "ArrowLeft ArrowRight Home End");
  const pan = (bars) => { const ts = chart.timeScale(), r = ts.getVisibleLogicalRange(); if (r) ts.setVisibleLogicalRange({ from: r.from + bars, to: r.to + bars }); };
  const step = () => { const r = chart.timeScale().getVisibleLogicalRange(); return r ? Math.max(1, Math.round((r.to - r.from) / 6)) : 10; };
  el.addEventListener("keydown", (e) => {
    if (e.key === "ArrowLeft") { pan(-step()); e.preventDefault(); }
    else if (e.key === "ArrowRight") { pan(step()); e.preventDefault(); }
    else if (e.key === "End") { chart.timeScale().scrollToRealTime(); e.preventDefault(); }
    else if (e.key === "Home") { chart.timeScale().fitContent(); e.preventDefault(); }
  });
  const nav = document.getElementById("chartNav");
  if (nav) nav.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-pan]"); if (!b) return;
    if (b.dataset.pan === "left") pan(-step()); else if (b.dataset.pan === "right") pan(step()); else chart.timeScale().scrollToRealTime();
  });
  let lastW = el.clientWidth;
  new ResizeObserver(() => {
    const w = el.clientWidth;
    chart.applyOptions({ width: w });
    // Built while hidden (e.g. behind the landing page) at width 0: re-fit the bars once it is visible.
    if (lastW < 50 && w >= 50) chart.timeScale().fitContent();
    lastW = w;
  }).observe(el);
  return chart;
}
function setSeries() {
  const ch = state.charts.main; if (!ch) return;
  if (state.charts.series) ch.removeSeries(state.charts.series);
  const c = chartColors();
  const last = state.bars && state.bars.length ? state.bars[state.bars.length - 1].close : 1000;
  const priceFormat = { type: "price", precision: last < 100 ? 3 : (last < 10000 ? 2 : 1), minMove: last < 100 ? 0.001 : (last < 10000 ? 0.01 : 0.1) };
  if (state.chartType === "candles") {
    state.charts.series = ch.addCandlestickSeries({ upColor: c.up, downColor: c.down, wickUpColor: c.up, wickDownColor: c.down, borderVisible: false, priceFormat });
  } else if (state.chartType === "bars") {
    state.charts.series = ch.addBarSeries({ upColor: c.up, downColor: c.down, thinBars: false, priceFormat });
  } else {
    const up = state.bars && state.bars.length && state.bars[state.bars.length - 1].close >= state.bars[0].close;
    const col = up ? c.up : c.down;
    state.charts.series = ch.addAreaSeries({ lineColor: col, lineWidth: 2, topColor: col + "50", bottomColor: col + "00", priceFormat });
  }
  paintSeries();
}
function paintSeries() {
  const sr = state.charts.series; if (!sr || !state.bars) return;
  sr.setData(state.chartType === "line" ? state.bars.map((b) => ({ time: b.time, value: b.close })) : state.bars);
}
function drawMini(candles) {           // kept name: called by loadMarket with closed 1h candles
  if (!window.LightweightCharts || !candles.length) return;
  if (!state.charts.main) state.charts.main = makeMainChart();
  const forming = state.bars && state.bars.length && state.bars[state.bars.length - 1].time > candles[candles.length - 1].time
    ? state.bars[state.bars.length - 1] : null;
  const symChanged = state.barsSym !== state.symbol;
  state.bars = candles.map((c) => ({ time: c.time, open: c.open, high: c.high, low: c.low, close: c.close }));
  if (forming && !symChanged) state.bars.push(forming);
  state.barsSym = state.symbol;
  if (!state.charts.series || symChanged) { setSeries(); state.charts.main.timeScale().fitContent(); }
  else paintSeries();
}
function liveBar(price, tSec) {         // fold a real trade / mark into the forming hourly candle
  if (!state.bars || !state.bars.length || !state.charts.series) return;
  const hs = Math.floor(tSec / 3600) * 3600;
  let bar = state.bars[state.bars.length - 1];
  if (bar.time < hs) { bar = { time: hs, open: price, high: price, low: price, close: price }; state.bars.push(bar); }
  else if (bar.time === hs) { bar.high = Math.max(bar.high, price); bar.low = Math.min(bar.low, price); bar.close = price; }
  else return;
  state.charts.series.update(state.chartType === "line" ? { time: bar.time, value: bar.close } : { ...bar });
}
function setForming(f) {
  if (!f || !state.bars || !state.bars.length) return;
  const last = state.bars[state.bars.length - 1];
  if (last.time === f.time) { last.open = f.open; last.high = Math.max(last.high, f.high); last.low = Math.min(last.low, f.low); last.close = f.close; }
  else if (f.time > last.time) state.bars.push({ ...f });
  if (state.charts.series) state.charts.series.update(state.chartType === "line" ? { time: f.time, value: f.close } : { ...state.bars[state.bars.length - 1] });
}

/* ── live stream: Delta public WebSocket (trades ~1-2/s), REST quote fallback every second ── */
state.live = { ws: null, sym: null, open: false, lastTrade: null, pending: null, raf: 0, pollT: 0 };
function applyTrade(price, tSec) {
  state.live.lastTrade = { price, tSec };
  if (state.live.raf) return;
  state.live.raf = requestAnimationFrame(() => {
    state.live.raf = 0;
    const lt = state.live.lastTrade; if (!lt) return;
    const dd = $$("#mStats dd"); dd[0].classList.remove("skel"); tweenPrice(dd[0], lt.price, state.symbol);
    const row = $(`#symTabs button[data-sym="${state.symbol}"] [data-w="px"]`); if (row) row.textContent = fmt(lt.price, lt.price < 100 ? 3 : 1);
    const st = $$("#statLine dd"); if (st[4]) { st[4].classList.remove("skel"); st[4].textContent = "$" + fmt(lt.price, lt.price < 100 ? 3 : 1); }
    liveBar(lt.price, lt.tSec);
    setFresh(Math.max(0, Date.now() / 1000 - lt.tSec), true);
  });
}
function connectLive() {
  const sym = state.symbol;
  if (state.live.ws && state.live.sym === sym && state.live.open) return;
  try { if (state.live.ws) state.live.ws.close(); } catch (e) { /* ignore */ }
  let ws;
  try { ws = new WebSocket("wss://socket.india.delta.exchange"); } catch (e) { startPoll(); return; }
  state.live = { ...state.live, ws, sym, open: false };
  const giveUp = setTimeout(() => { if (!state.live.open) startPoll(); }, 5000);
  ws.onopen = () => {
    state.live.open = true; clearTimeout(giveUp); stopPoll(); $("#liveDot").classList.add("on");
    ws.send(JSON.stringify({ type: "subscribe", payload: { channels: [{ name: "all_trades", symbols: [sym] }] } }));
  };
  ws.onmessage = (ev) => {
    let m; try { m = JSON.parse(ev.data); } catch (e) { return; }
    if (m.symbol !== state.symbol) return;
    if (m.type === "all_trades") applyTrade(parseFloat(m.price), m.timestamp / 1e6);
    else if (m.type === "all_trades_snapshot" && m.trades && m.trades.length) applyTrade(parseFloat(m.trades[0].price), m.trades[0].timestamp / 1e6);
  };
  ws.onclose = () => { state.live.open = false; $("#liveDot").classList.remove("on"); if (state.live.ws === ws) { startPoll(); setTimeout(connectLive, 4000); } };
  ws.onerror = () => { try { ws.close(); } catch (e) { /* ignore */ } };
}
async function loadQuote() {
  try {
    const q = await api("/api/v1/quote/" + state.symbol);
    if (q.symbol !== state.symbol) return;
    setForming(q.forming);
    const st = $$("#statLine dd");
    const vals = [q.high_24h && "$" + fmt(q.high_24h, q.high_24h < 100 ? 3 : 1), q.low_24h && "$" + fmt(q.low_24h, q.low_24h < 100 ? 3 : 1),
      usd(q.volume_24h_usd), usd(q.oi_usd)];
    vals.forEach((v, i) => { if (st[i]) { st[i].classList.remove("skel"); st[i].textContent = v || "—"; } });
    if (!state.live.open) applyTrade(q.mark_price, q.data_time || Date.now() / 1000);
    $("#ovMeta").textContent = `${state.symbol} · updated ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`;
  } catch (e) { /* keep last */ }
}
function startPoll() { if (!state.live.pollT) state.live.pollT = setInterval(loadQuote, 1000); }
function stopPoll() { if (state.live.pollT) { clearInterval(state.live.pollT); state.live.pollT = 0; } }

/* ── market overview: real movers from all Delta perpetuals ─────────────────── */
function renderMovers(tickers) {
  const liquid = tickers.filter((t) => t.volume_24h_usd >= 1e6);
  const row = (t) => `<li><span><b>${esc(t.symbol.replace(/USD$/, ""))}</b><small>${esc(t.name)}</small></span><span class="px">${fmt(t.price, priceDp(t.price))}</span><span class="ch ${t.change_24h_pct >= 0 ? "up" : "down"}">${pct(t.change_24h_pct, 2)}</span></li>`;
  const byChg = [...liquid].sort((x, y) => y.change_24h_pct - x.change_24h_pct);
  $("#gainers").innerHTML = byChg.slice(0, 5).map(row).join("") || `<li class="muted">No data</li>`;
  $("#losers").innerHTML = byChg.slice(-5).reverse().map(row).join("") || `<li class="muted">No data</li>`;
}

/* ── Beta: live risk scanner ─────────────────────────────────────────────────── */
state.scan = { rows: [], sort: "volume_24h_usd", asc: false, tier: "all", q: "", all: false, timer: 0 };
async function loadScanner() {
  try {
    const d = await api("/api/v1/beta/scanner");
    state.scan.rows = d.rows;
    const t = d.tiers || {};
    const sum = $$("#scanSum b");
    [String(d.count), (d.median_safe_leverage || "—") + "×", `${t.calm || 0} / ${t.elevated || 0} / ${t.extreme || 0}`, String(t.thin || 0)]
      .forEach((v, i) => { sum[i].classList.remove("skel"); sum[i].textContent = v; });
    $("#scanAsOf").textContent = "Updated " + new Date(d.as_of * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    $("#scanMethod").textContent = Object.values(d.method).join(" · ");
    renderScanner();
  } catch (e) { $("#scanTable tbody").innerHTML = `<tr><td colspan="9">${errBox(e, "Scanner unavailable")}</td></tr>`; }
}
function renderScanner() {
  const sc = state.scan, q = sc.q.trim().toLowerCase();
  let rows = sc.rows.filter((r) => (sc.tier === "all" || r.tier === sc.tier) && (!q || r.symbol.toLowerCase().includes(q) || r.name.toLowerCase().includes(q)));
  const k = sc.sort;
  rows.sort((x, y) => { const a = x[k], b = y[k]; if (a === null || a === undefined) return 1; if (b === null || b === undefined) return -1;
    return (typeof a === "string" ? a.localeCompare(b) : a - b) * (sc.asc ? 1 : -1); });
  const total = rows.length;
  if (!sc.all) rows = rows.slice(0, 40);
  $("#scanMore").textContent = sc.all ? "Show fewer" : `Show all ${total}`;
  $("#scanMore").hidden = total <= 40;
  $$("#scanTable th[data-sort]").forEach((th) => { th.classList.toggle("sorted", th.dataset.sort === k); th.classList.toggle("asc", th.dataset.sort === k && sc.asc); });
  $("#scanTable tbody").innerHTML = rows.length ? rows.map((r) => `<tr>
    <td><b>${esc(r.symbol.replace(/USD$/, ""))}</b><small>${esc(r.name)}</small></td>
    <td class="r">${fmt(r.price, priceDp(r.price))}</td>
    <td class="r ${r.change_24h_pct >= 0 ? "up" : "down"}">${pct(r.change_24h_pct, 2)}</td>
    <td class="r">${r.sigma_daily_pct === null ? "—" : fmt(r.sigma_daily_pct, 2) + "%"}</td>
    <td><span class="levbar"><i style="--w:${Math.min(100, (r.safe_leverage || 0) / 50 * 100)}%"></i><b>${r.safe_leverage ? r.safe_leverage + "×" : "—"}</b></span></td>
    <td class="r">${r.funding_annual_pct === null ? "—" : (r.funding_annual_pct > 0 ? "+" : "") + fmt(r.funding_annual_pct, 1) + "%"}</td>
    <td class="r">${r.spread_bps === null ? "—" : fmt(r.spread_bps, r.spread_bps < 10 ? 2 : 0) + " bps"}</td>
    <td class="r">${usd(r.volume_24h_usd)}</td>
    <td><span class="tier ${esc(r.tier)}">${esc(r.tier)}</span></td></tr>`).join("") : `<tr><td colspan="9" class="muted">No instruments match.</td></tr>`;
}
function initScanner() {
  $("#scanQ").addEventListener("input", debounce((e) => { state.scan.q = e.target.value; renderScanner(); }, 150));
  bindSeg($("#scanTier"), "tier", (v) => { state.scan.tier = v; renderScanner(); });
  $$("#scanTable th[data-sort]").forEach((th) => th.addEventListener("click", () => {
    const k = th.dataset.sort; state.scan.asc = state.scan.sort === k ? !state.scan.asc : (k === "symbol" || k === "tier"); state.scan.sort = k; renderScanner(); }));
  $("#scanMore").addEventListener("click", () => { state.scan.all = !state.scan.all; renderScanner(); });
}


/* ── landing: live mosaic of Delta's most traded perpetuals + real counters ── */
const mosaicEls = {};
function renderMosaic(tickers) {
  const box = $("#lMosaic"); if (!box) return;
  const w = box.clientWidth || window.innerWidth, h = box.clientHeight || window.innerHeight;
  const cols = Math.max(3, Math.round(w / 170)), rows = Math.max(4, Math.ceil(h / 104));
  const n = Math.min(tickers.length, cols * rows);
  box.style.setProperty("--cols", cols);
  const tint = (c) => { const a = Math.min(0.55, 0.08 + Math.abs(c) / 14); return `color-mix(in srgb, ${c >= 0 ? "var(--allow)" : "var(--block)"} ${Math.round(a * 100)}%, var(--bg))`; };
  if (box.dataset.n !== String(n)) {
    box.innerHTML = tickers.slice(0, n).map((t, i) => `<div class="m-tile" data-s="${esc(t.symbol)}" style="--d:${(i % cols) * 22 + Math.floor(i / cols) * 40}ms">
      <b>${esc(t.symbol.replace(/USD$/, ""))}</b><span class="px">${fmt(t.price, priceDp(t.price))}</span><span class="ch">${pct(t.change_24h_pct, 2)}</span></div>`).join("");
    box.dataset.n = String(n);
    $$(".m-tile", box).forEach((el) => { mosaicEls[el.dataset.s] = el; });
  }
  tickers.slice(0, n).forEach((t) => {
    const el = mosaicEls[t.symbol]; if (!el) return;
    el.style.background = tint(t.change_24h_pct);
    const px = el.querySelector(".px"), prev = el._p; el._p = t.price;
    px.textContent = fmt(t.price, priceDp(t.price));
    el.querySelector(".ch").textContent = pct(t.change_24h_pct, 2);
    if (prev !== undefined && prev !== t.price && !reduceMotion) { el.classList.remove("pulse-up", "pulse-down"); void el.offsetWidth; el.classList.add(t.price > prev ? "pulse-up" : "pulse-down"); }
  });
}
/* rolling taglines under the logo: each line rolls out upward like a die face and the next rolls in */
let rollTimer = 0;
function startRoll() {
  const box = $("#lRoll"); if (!box || rollTimer) return;
  const lines = $$(".l-sub", box);
  let i = 0;
  const next = () => {
    if (!document.body.classList.contains("is-landing") || box.matches(":hover")) return;
    const cur = lines[i], nxt = lines[(i + 1) % lines.length];
    cur.className = "l-sub out"; cur.setAttribute("aria-hidden", "true");
    nxt.className = "l-sub on"; nxt.removeAttribute("aria-hidden");
    setTimeout(() => { if (cur.className === "l-sub out") cur.className = "l-sub"; }, 700);
    i = (i + 1) % lines.length;
  };
  rollTimer = setInterval(next, reduceMotion ? 6000 : 4200);
}
let landingLoaded = 0;
async function loadLanding() {
  startRoll();
  if (state.tickersData) renderMosaic(state.tickersData);
  if (Date.now() - landingLoaded < 15000) return;
  landingLoaded = Date.now();
  const dd = $$("#lStats dd");
  const put = (i, html) => { if (dd[i]) { dd[i].classList.remove("skel"); dd[i].innerHTML = html; runCounts(dd[i]); } };
  try { const t = await api("/api/v1/tickers"); state.tickersData = t.tickers; renderMosaic(t.tickers); put(0, cu("lperps", t.count, "int")); } catch (e) { put(0, "—"); }
  try { const sc = await api("/api/v1/beta/scanner"); put(1, cu("llev", sc.median_safe_leverage || 0, "int") + "×"); } catch (e) { put(1, "—"); }
  try {
    const m = await api("/api/v1/metrics");
    const n = Object.values(m.decisions_by_action || {}).reduce((a, b) => a + b, 0);
    put(2, cu("ldec", n, "int"));
    const lat = (m.latency_ms || {}).check;
    put(3, lat ? cu("llat", lat.p50, "int") + " ms" : "—");
  } catch (e) { put(2, "—"); put(3, "—"); }
}
window.addEventListener("resize", debounce(() => { if (document.body.classList.contains("is-landing") && state.tickersData) { $("#lMosaic").dataset.n = ""; renderMosaic(state.tickersData); } }, 200));


/* ── Night Watch ─────────────────────────────────────────────────────────────── */
state.nw = { briefH: 12, timer: 0, side: "long", nightsFor: null };
const NW_GLYPH = { HOLD: "✓", ALERT: "!", HEDGE: "◆", STOP: "■", NONE: "–", STOPPED: "■", LIQUIDATED: "✕", SENT: "↗", CONFIG: "⚙" };
const tShort = (sec) => new Date(sec * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
function nwSegSet(id, attr, val) { $$(`#${id} button`).forEach((b) => { const on = b.dataset[attr] === String(val); b.classList.toggle("on", on); b.setAttribute("aria-pressed", on ? "true" : "false"); }); }

function renderNwSymbol(v, pending) {
  const tag = `<span class="tag ${esc(v.action)}">${NW_GLYPH[v.action] || ""} ${esc(v.action === "NONE" ? "No position" : v.action)}</span>`;
  if (v.action === "NONE") return `<div class="nw-sym"><div class="nw-sym-h"><b>${esc(v.symbol)}</b>${tag}</div><p class="nw-reason">No open ${esc(v.symbol)} position on your Delta account. Mark ${fmt(v.mark, v.mark < 100 ? 3 : 1)}.</p></div>`;
  const vr = Math.min(100, v.var95_usd / v.loss_budget_usd * 100);
  const lr = v.liq_moves === null ? null : Math.max(0, Math.min(100, v.min_liq_moves / Math.max(v.liq_moves, 0.01) * 100));
  const cls = (x) => (x >= 100 ? "bad" : x >= 80 ? "warn" : "");
  const pend = Object.entries(pending || {}).find(([, p]) => p.symbol === v.symbol);
  return `<div class="nw-sym">
    <div class="nw-sym-h"><b>${esc(v.symbol)}</b>${tag}</div>
    <div class="nw-pos"><span class="${v.size > 0 ? "long" : "short"}">${v.size > 0 ? "+" : ""}${v.size} ${v.size > 0 ? "long" : "short"}</span> · entry ${v.entry ? fmt(v.entry, 2) : "—"} · mark ${fmt(v.mark, v.mark < 100 ? 3 : 1)} · σ ${fmt(v.sigma_h_pct, 2)}%/h</div>
    <div class="nw-meter"><div class="top"><span>Possible loss, next ${esc(v.horizon_h)}h</span><span><b>${usd(v.var95_usd, 2)}</b> of ${usd(v.loss_budget_usd, 0)}</span></div>
      <div class="nw-bar ${cls(vr)}"><i style="--w:${vr}%"></i></div></div>
    ${lr === null ? "" : `<div class="nw-meter"><div class="top"><span>Liquidation at ${fmt(v.liq_price, 2)}</span><span><b>${fmt(v.liq_moves, 1)}</b> moves away · need ${esc(v.min_liq_moves)}</span></div>
      <div class="nw-bar ${cls(lr)}"><i style="--w:${lr}%"></i></div></div>`}
    <p class="nw-reason">${esc(v.reason)}</p>
    ${pend ? `<div class="nw-prop"><span><b>Ready:</b> ${esc(pend[1].text)}</span><button type="button" class="btn small hedge" data-nwact="${esc(pend[0])}">Send to Delta</button></div>`
      : (v.proposal ? `<div class="nw-prop"><span>${esc(v.proposal.text)}</span></div>` : "")}
  </div>`;
}
function nwEventText(e) {
  const p = e.payload || {}, kind = (e.event || "").replace("watch.", "").toUpperCase();
  if (kind === "CONFIG") return `Settings: ${p.config.enabled ? "on" : "off"}, ${esc(p.config.mode)}, max loss ${usd(p.config.loss_budget_usd)}, buffer ${esc(p.config.min_liq_moves)} moves.`;
  if (kind === "SENT") return `<b>Sent to Delta</b>: ${esc(p.proposal ? p.proposal.text : "")}${p.result && p.result.delta_order_id ? " · #" + esc(p.result.delta_order_id) : ""}`;
  const st = p.status ? ` <b>${esc(p.status)}</b>` : "";
  const res = p.result && p.result.delta_order_id ? ` · Delta #${esc(p.result.delta_order_id)}` : (p.error ? ` · ${esc(p.error)}` : "");
  return `${esc(p.symbol || "")}: ${esc(p.reason || "")}${st}${res}`;
}
function renderNwEvents(list, el) {
  el.innerHTML = list.length ? list.map((e) => { const k = (e.event || "").replace("watch.", "").toUpperCase();
    return `<li><time>${tShort(e.time)}</time><span class="tag ${esc(k)}">${NW_GLYPH[k] || ""} ${esc(k)}</span><span class="t">${nwEventText(e)}</span></li>`; }).join("")
    : `<li class="muted small">No events yet.</li>`;
}
async function loadNw() {
  try {
    const st = await api("/api/v1/watch");
    const c = st.config;
    nwSegSet("nwOn", "on", c.enabled ? 1 : 0); nwSegSet("nwMode", "mode", c.mode);
    if (document.activeElement && !document.activeElement.closest(".nw-controls")) {
      $("#nwBudget").value = c.loss_budget_usd; $("#nwLiq").value = c.min_liq_moves; $("#nwHorizon").value = c.horizon_h;
    }
    document.body.classList.toggle("nw-on", !!c.enabled);
    const syms = Object.values(st.symbols || {});
    if (syms.length) $("#nwLive").innerHTML = syms.map((v) => renderNwSymbol(v, st.pending)).join("");
    $("#nwMeta").textContent = st.last_error ? "Last check failed: " + st.last_error
      : c.enabled ? `On · ${c.mode === "auto" ? "auto-protect" : c.mode === "prepare" ? "prepares orders for you" : "alerts only"} · checked ${st.last_tick ? tShort(st.last_tick) : "—"} · every 30 s`
      : "Off. Turn it on to guard your Delta positions every 30 seconds.";
    renderNwEvents(st.events || [], $("#nwEvents"));
  } catch (e) { $("#nwLive").innerHTML = errBox(e, "Night Watch unavailable"); }
  loadNwBrief();
}
async function loadNwBrief() {
  try {
    const b = await api(`/api/v1/watch/brief?hours=${state.nw.briefH}&lang=${state.lang}`);
    $("#nwBrief").textContent = b.text; if (state.lang === "hi") $("#nwBrief").setAttribute("lang", "hi"); else $("#nwBrief").removeAttribute("lang");
    const k = b.counts;
    $("#nwCounts").innerHTML = `<div>Events<b>${k.events}</b></div><div>Alerts<b>${k.alerts}</b></div><div>Risk actions<b>${k.actions}</b></div><div>Sent to Delta<b>${k.sent}</b></div>`;
  } catch (e) { $("#nwBrief").textContent = e.message; }
}
async function nwSaveConfig(extra) {
  const body = { loss_budget_usd: parseFloat($("#nwBudget").value) || 50, min_liq_moves: parseFloat($("#nwLiq").value) || 2,
    horizon_h: parseFloat($("#nwHorizon").value) || 8, ...extra };
  try { await api("/api/v1/watch/config", body); $("#nwSaved").textContent = "Saved"; setTimeout(() => { $("#nwSaved").textContent = ""; }, 1500); }
  catch (e) { $("#nwSaved").textContent = e.message; }
  loadNw();
}
async function nwCheckNow() {
  const b = $("#nwCheck"); b.disabled = true; b.textContent = "Checking…";
  try { await nwSaveConfig({}); await api("/api/v1/watch/tick", {}); } catch (e) { $("#nwLive").innerHTML = errBox(e, "Check failed"); }
  b.disabled = false; b.textContent = "Check now"; loadNw();
}

/* replay */
async function loadNwNights() {
  if (state.nw.nightsFor === state.symbol) return;
  try {
    const n = await api("/api/v1/watch/nights/" + state.symbol);
    $("#nwNight").innerHTML = n.map((x) => `<option value="${esc(x.start)}">${esc(x.label)} · ${esc(x.start.slice(0, 16).replace("T", " "))} UTC</option>`).join("");
    const crash = n.find((x) => x.key === "flash_crash"); if (crash) $("#nwNight").value = crash.start;
    state.nw.nightsFor = state.symbol; runNwReplay();
  } catch (e) { $("#nwResult").innerHTML = errBox(e, "No nights available"); }
}
const runNwReplay = debounce(async () => {
  const body = { symbol: state.symbol, start: $("#nwNight").value, side: state.nw.side, size: Math.max(1, Math.round(parseFloat($("#nwRSize").value) || 100)),
    leverage: Math.max(1, Math.min(100, parseFloat($("#nwRLev").value) || 10)), loss_budget_usd: Math.max(1, parseFloat($("#nwRBudget").value) || 100),
    min_liq_moves: Math.max(0.5, parseFloat($("#nwRLiq").value) || 2), hours: 24 };
  if (!body.start) return;
  try {
    const r = await api("/api/v1/watch/replay", body);
    const w = r.without, wi = r.with;
    $("#nwResult").innerHTML = `
      <div><div class="k">Without Night Watch</div><div class="v ${w.pnl_usd >= 0 ? "up" : "down"}">${usd(w.pnl_usd, 2)}</div><div class="d">${w.liquidated ? "<b class='down'>Liquidated</b> at " + esc(w.liquidated_at.slice(11, 16)) + " UTC, margin " + usd(r.margin_usd, 2) + " gone" : "Held to the end of the night"}</div></div>
      <div><div class="k">With Night Watch</div><div class="v ${wi.pnl_usd >= 0 ? "up" : "down"}">${usd(wi.pnl_usd, 2)}</div><div class="d">${wi.liquidated ? "Still liquidated" : wi.exit === "stopped" ? "Exited at the protective stop" : "Not liquidated"} · ${wi.orders} protective order${wi.orders === 1 ? "" : "s"}</div></div>
      <div><div class="k">Difference</div><div class="v ${r.saved_usd >= 0 ? "up" : "down"}">${r.saved_usd >= 0 ? "+" : ""}${usd(r.saved_usd, 2)}</div><div class="d">${r.saved_usd >= 0 ? "kept by the trader" : "cost of protection this night"}</div></div>
      <div><div class="k">Position</div><div class="v">${esc(r.side)} ${r.size}</div><div class="d">${esc(r.leverage)}× · entry ${fmt(r.entry, 2)} · liquidation ${fmt(r.liquidation_price, 2)}</div></div>`;
    drawNwChart(r);
    renderNwEvents(r.timeline.filter((e) => e.action !== "HOLD" || r.timeline.length < 30).map((e) => ({ time: Date.parse(e.time) / 1000, event: "watch." + e.action.toLowerCase(),
      payload: { symbol: "", reason: (e.reason || "") + (e.closed ? ` Closed ${e.closed}.` : "") + (e.stop_price ? ` Stop ${fmt(e.stop_price, 2)}.` : "") } })), $("#nwReplayTl"));
  } catch (e) { $("#nwResult").innerHTML = errBox(e, "Replay failed"); }
}, 250);
function drawNwChart(r) {
  const el = $("#nwChart"); if (!window.LightweightCharts || !el) return;
  if (!state.charts.nw) {
    const c = chartColors();
    state.charts.nw = LightweightCharts.createChart(el, { height: el.clientHeight || 320,
      layout: { background: { color: "transparent" }, textColor: c.text, fontFamily: "-apple-system, BlinkMacSystemFont, Inter, system-ui, sans-serif", fontSize: 11.5 },
      grid: { vertLines: { visible: false }, horzLines: { color: c.grid, style: 1 } }, rightPriceScale: { borderVisible: false },
      timeScale: { borderVisible: false, timeVisible: true, secondsVisible: false }, handleScale: { mouseWheel: true, pinch: true },
      handleScroll: { mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false } });
    let lastW = el.clientWidth;
    new ResizeObserver(() => { const w = el.clientWidth; state.charts.nw.applyOptions({ width: w }); if (lastW < 50 && w >= 50) state.charts.nw.timeScale().fitContent(); lastW = w; }).observe(el);
  }
  const ch = state.charts.nw, c = chartColors();
  if (state.charts.nwSeries) ch.removeSeries(state.charts.nwSeries);
  const sr = state.charts.nwSeries = ch.addCandlestickSeries({ upColor: c.up, downColor: c.down, wickUpColor: c.up, wickDownColor: c.down, borderVisible: false });
  sr.setData(r.prices);
  sr.createPriceLine({ price: r.liquidation_price, color: c.down, lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: "liquidation" });
  sr.createPriceLine({ price: r.entry, color: c.text, lineWidth: 1, lineStyle: 1, axisLabelVisible: true, title: "entry" });
  const stops = r.timeline.filter((e) => e.stop_price);
  stops.forEach((e) => sr.createPriceLine({ price: e.stop_price, color: hexOf("--hedge"), lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: "Night Watch stop" }));
  const hour = (iso) => Math.floor(Date.parse(iso) / 1000 / 3600) * 3600;
  const marks = [];
  r.timeline.forEach((e) => {
    if (e.action === "HEDGE") marks.push({ time: hour(e.time), position: r.side === "long" ? "aboveBar" : "belowBar", color: hexOf("--hedge"), shape: "circle", text: "cut " + e.closed });
    if (e.action === "STOP") marks.push({ time: hour(e.time), position: "aboveBar", color: hexOf("--hedge"), shape: "square", text: "stop set" });
    if (e.action === "STOPPED") marks.push({ time: hour(e.time), position: "belowBar", color: hexOf("--resize"), shape: r.side === "long" ? "arrowDown" : "arrowUp", text: "exit" });
  });
  if (r.without.liquidated) marks.push({ time: hour(r.without.liquidated_at), position: r.side === "long" ? "belowBar" : "aboveBar", color: c.down, shape: "arrowUp", text: "liquidated without NW" });
  marks.sort((a, b) => a.time - b.time);
  sr.setMarkers(marks);
  ch.timeScale().fitContent();
}

/* history study */
let nwStudyFor = null;
async function loadNwStudy() {
  if (nwStudyFor === state.symbol) return;
  nwStudyFor = state.symbol;
  $("#nwStudyMeta").textContent = `Computing every night of ${state.symbol} history…`;
  try {
    const s = await api("/api/v1/watch/study/" + state.symbol);
    const t = s.total, b = $$("#nwStudySum b");
    [String(t.nights), String(t.liquidated_without), String(t.liquidated_with), usd(t.margin_lost_without_usd)].forEach((v, i) => { b[i].classList.remove("skel"); b[i].textContent = v; });
    $("#nwStudyTable tbody").innerHTML = s.rows.map((x) => `<tr><td><b>${esc(x.leverage)}×</b></td><td class="r">${x.nights}</td><td class="r down">${x.liquidated_without}</td><td class="r">${x.liquidated_with}</td><td class="r up"><b>${x.prevented}</b></td><td class="r">${usd(x.margin_lost_without_usd)}</td><td class="r">${x.orders.toLocaleString()}</td></tr>`).join("");
    $("#nwStudyMeta").textContent = `${state.symbol} · ${s.history_from.slice(0, 10)} → ${s.history_to.slice(0, 10)} · real Delta hourly candles`;
    $("#nwStudyMethod").textContent = "Method: " + s.method + " Every protective order is a real reduce-only order on Delta, so protection adds order flow instead of removing it.";
  } catch (e) { nwStudyFor = null; $("#nwStudyTable tbody").innerHTML = `<tr><td colspan="7">${errBox(e, "Study unavailable")}</td></tr>`; }
}
function initNw() {
  $("#nwOn").addEventListener("click", (e) => { const b = e.target.closest("button[data-on]"); if (b) nwSaveConfig({ enabled: b.dataset.on === "1" }); });
  $("#nwMode").addEventListener("click", (e) => { const b = e.target.closest("button[data-mode]"); if (!b) return;
    if (b.dataset.mode === "auto" && !window.confirm("Auto-protect sends reduce-only orders and stops to your Delta account without asking. They can only shrink your positions. Turn it on?")) return;
    nwSaveConfig({ mode: b.dataset.mode }); });
  ["#nwBudget", "#nwLiq", "#nwHorizon"].forEach((id) => $(id).addEventListener("change", () => nwSaveConfig({})));
  $("#nwCheck").addEventListener("click", nwCheckNow);
  $("#nwLive").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-nwact]"); if (!b) return;
    b.disabled = true; b.textContent = "Sending…";
    try { const r = await api("/api/v1/watch/act", { action_id: b.dataset.nwact }); b.textContent = r.delta_order_id ? "Sent · #" + r.delta_order_id : "Sent"; }
    catch (er) { b.textContent = er.message; }
    setTimeout(() => { loadNw(); loadDesk(); }, 1500);
  });
  $("#nwBriefH").addEventListener("click", (e) => { const b = e.target.closest("button[data-h]"); if (!b) return; state.nw.briefH = +b.dataset.h; nwSegSet("nwBriefH", "h", b.dataset.h); loadNwBrief(); });
  bindSeg($("#nwSide"), "side", (v) => { state.nw.side = v; runNwReplay(); });
  $$("#nwReplayForm input, #nwReplayForm select").forEach((i) => i.addEventListener("input", runNwReplay));
}

/* ── views (top bar) ─────────────────────────────────────────────────────────── */
const VIEWS = ["landing", "markets", "trade", "watch", "guard", "contract", "protect", "value", "activity", "beta"];
function route() {
  const h = (location.hash && location.hash !== "#/" && location.hash !== "#") ? location.hash : "#/landing";
  let view = null, target = null;
  if (h.startsWith("#/")) view = h.slice(2);
  else { target = document.getElementById(decodeURIComponent(h.slice(1))); const host = target && target.closest("[data-view]"); view = host ? host.dataset.view : null; }
  if (!VIEWS.includes(view)) view = "landing";
  $$("main [data-view]").forEach((sec) => { const vs = sec.dataset.view.split(" "); sec.hidden = !(vs.includes(view) || (vs.includes("all") && view !== "landing")); });
  document.body.classList.toggle("is-landing", view === "landing");
  document.body.dataset.view = view;
  if (view === "landing") loadLanding();
  $$(".stepper a[data-nav]").forEach((a) => { const on = a.dataset.nav === view; a.classList.toggle("active", on); if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
  if (target && target.dataset.view !== "all") requestAnimationFrame(() => target.scrollIntoView({ block: "start" })); else window.scrollTo({ top: 0 });
  clearInterval(state.scan.timer);
  if (view === "beta") { loadScanner(); state.scan.timer = setInterval(loadScanner, 10000); }
  clearInterval(state.nw.timer);
  if (view === "watch") { loadNw(); loadNwNights(); loadNwStudy(); state.nw.timer = setInterval(loadNw, 10000); }
  if (view === "value" && !$("#pane-replay").hidden) loadReplay();
  document.title = view === "landing" ? "Sentinel · Every order, checked" : `Sentinel · ${view[0].toUpperCase() + view.slice(1)}`;
  if (state.charts.main && (view === "markets" || view === "trade")) requestAnimationFrame(() => state.charts.main.applyOptions({ width: $("#miniChart").clientWidth }));
}

/* ── 1. contract ────────────────────────────────────── */
async function loadContract() {
  const box = $("#contractBox");
  box.setAttribute("aria-busy", "true");
  box.innerHTML = `<div class="skel block"></div><div class="skel block"></div>`;
  try {
    const c = await api("/api/v1/contract", { symbol: state.symbol, strategy: state.strategy });
    state.contract = c;
    renderContract(c);
    drawCalib(c.calibration);
    loadScenarios();
  } catch (e) { box.innerHTML = errBox(e, "Could not build the contract"); }
  box.setAttribute("aria-busy", "false");
}

function heatColor(bps, maxAbs) {
  if (bps === null) return css("--sunk");
  const a = Math.min(1, Math.abs(bps) / (maxAbs || 1));
  const base = bps >= 0 ? css("--allow") : css("--block");
  return `color-mix(in srgb, ${base} ${Math.round(12 + a * 58)}%, ${css("--surface")})`;
}

function renderContract(c) {
  const bt = c.backtest, g = c.grade_detail, d = c.drift;
  const lvl = Math.min(1, d.level || 0);
  const drCls = d.mode === 1 ? "" : d.mode === 0.5 ? "warn" : "fail";
  const here = c.current_regime ? c.current_regime.cell : -1;
  const cells = c.edge_map.flat();
  const maxAbs = Math.max(...cells.map((x) => Math.abs(x.shrunk_bps || 0)), 1);
  const gradeWhy = { A: "strong evidence of a real edge", B: "likely a real edge", C: "weak evidence of an edge", D: "no reliable edge on Delta history", F: "reliably loses on Delta history" }[c.grade];
  const sig = c.current_signal > 0 ? "long" : c.current_signal < 0 ? "short" : "flat";
  let heat = `<div class="ax"></div>` + ["Choppy", "Mixed", "Trending"].map((t) => `<div class="ax top">${t}</div>`).join("");
  c.edge_map.forEach((row, v) => {
    heat += `<div class="ax">${["Low vol", "Mid vol", "High vol"][v]}</div>`;
    row.forEach((cell, e) => {
      const idx = v * 3 + e;
      heat += `<div class="cell${idx === here ? " here" : ""}" style="background:${heatColor(cell.shrunk_bps, maxAbs)}" aria-label="${esc(cell.vol)} ${esc(cell.trend)}: ${cell.shrunk_bps === null ? "no data" : cell.shrunk_bps + " basis points per trade"}, ${cell.n} trades">
        <b>${cell.shrunk_bps === null ? "—" : (cell.shrunk_bps > 0 ? "+" : "") + fmt(cell.shrunk_bps, 0)}</b><span>n=${cell.n}${cell.win_rate !== null ? " · " + Math.round(cell.win_rate * 100) + "% win" : ""}</span></div>`;
    });
  });
  $("#contractBox").innerHTML = `
    <div class="label-card">
      <div class="label-top">
        <div class="grade ${esc(c.grade)}" aria-label="Go-live grade ${esc(c.grade)}">${esc(c.grade)}</div>
        <div><h3>${esc(c.strategy_name)} · ${esc(c.symbol)}</h3>
        <p>Go-live grade: ${esc(gradeWhy)}. ${esc(c.history_from.slice(0, 10))} → ${esc(c.history_to.slice(0, 10))} · hourly bars from ${esc(c.candle_source || "Delta")}</p></div>
      </div>
      <dl class="rows">
        <div><dt>Closed trades (backtest)</dt><dd>${c.n_trades}</dd></div>
        <div><dt>Total return, net of fees</dt><dd class="${bt.total_return >= 0 ? "up" : "down"}">${pct(bt.total_return * 100)}</dd></div>
        <div><dt>Max drawdown</dt><dd>${pct(bt.max_drawdown * 100)}</dd></div>
        <div><dt>Win rate · avg trade</dt><dd>${fmt(bt.win_rate * 100, 0)}% · ${pct(bt.avg_trade * 100, 2)}</dd></div>
        <div><dt><span class="term" tabindex="0" data-tip="How sure we can be the average trade is really above zero, after penalising for testing 4 strategies. 0 means no evidence.">P(edge is real)</span> · t-stat</dt><dd>${fmt(g.prob_edge_real * 100, 0)}% · ${fmt(g.t_stat, 2)}</dd></div>
        <div><dt><span class="term" tabindex="0" data-tip="CUSUM drift: adds up how far live trades fall short of the backtest. Crossing the limit halves size, a second breach pauses the strategy.">Drift (live vs backtest)</span></dt><dd>${esc(d.status)}</dd></div>
      </dl>
      <div class="meter ${drCls}" role="meter" aria-label="Drift level" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(lvl * 100)}"><i style="width:${Math.max(2, lvl * 100)}%"></i></div>
      <p class="small muted">Live window: last ${d.live_window_days} days · ${d.live_trades} trades · mean ${d.live_mean === null ? "—" : pct(d.live_mean * 100, 2)} vs backtest ${pct(d.contract_mean * 100, 2)}. Strategy signal now: <b>${sig}</b>.</p>
      <span class="badge-preview" title="Preview of a verified badge in Algo Builder / Marketplace">◆ Sentinel verified · grade ${esc(c.grade)} · ${esc(d.status)}</span>
    </div>
    <div class="heat-wrap">
      <h4>Regime edge map <span class="muted small">(shrunk bps per trade, n = sample size)</span></h4>
      <div class="heat" role="group" aria-label="Expected edge by market regime">${heat}</div>
      <div class="legend"><span><i style="background:var(--allow)"></i>makes money here</span><span><i style="background:var(--block)"></i>loses money here</span><span>Small samples are pulled toward the overall average (empirical Bayes), so thin cells can't look heroic.</span></div>
      ${c.grade === "D" || c.grade === "F" ? `<p class="small" style="margin-top:12px">Honest result: this common template does not make money on Delta's own history after fees. That is exactly why a bot should not fire it blindly in every market.</p>` : ""}
    </div>
    ${calibHtml(c.calibration)}`;
}

function calibHtml(cal) {
  if (!cal || !cal.buckets || !cal.buckets.length) return "";
  const sig = Math.abs(cal.spearman) > 2 * cal.spearman_se;
  return `<details class="more calib" id="calibDetails"><summary>Self-calibration <span class="muted">did Sentinel's predicted edge hold up? walk-forward, n=${cal.n}</span></summary>
    <div class="chart-wrap small-chart"><canvas id="calibChart" role="img" aria-label="Predicted versus realised edge by bucket"></canvas></div>
    <p class="small muted">Rank correlation ${fmt(cal.spearman, 2)} ± ${fmt(cal.spearman_se, 2)}: ${sig ? "the prediction carries real signal" : "<b>weak on its own</b>: it helps mainly at the low end (the trades it blocks), and most protection comes from the risk, leverage, slippage and drift checks"}. Positive-edge trades averaged ${esc(cal.positive_edge.mean_bps)} bps (n=${cal.positive_edge.n}), the rest ${esc(cal.non_positive_edge.mean_bps)} bps (n=${cal.non_positive_edge.n}).</p></details>`;
}
function drawCalib(cal) {
  if (!window.Chart || !cal || !cal.buckets || !cal.buckets.length || !$("#calibChart")) return;
  const det = $("#calibDetails");
  if (det && !det.open) { det.addEventListener("toggle", () => det.open && drawCalib(cal), { once: true }); return; }
  chartDefaults();
  if (state.charts.calib) state.charts.calib.destroy();
  state.charts.calib = new Chart($("#calibChart"), { type: "bar",
    data: { labels: cal.buckets.map((b, i) => (["lowest predicted", "low", "middle", "high", "highest predicted"][i] || "q" + (i + 1)) + " (n=" + b.n + ")"),
      datasets: [{ label: "Predicted (bps)", data: cal.buckets.map((b) => b.predicted_bps), backgroundColor: hexOf("--accent") + "55", borderRadius: 4, maxBarThickness: 34 },
                 { label: "Realised (bps)", data: cal.buckets.map((b) => b.realised_bps), backgroundColor: cal.buckets.map((b) => b.realised_bps >= 0 ? hexOf("--allow") + "CC" : hexOf("--block") + "CC"), borderRadius: 4, maxBarThickness: 34 }] },
    options: { responsive: true, maintainAspectRatio: false,
      plugins: { legend: { position: "bottom", align: "start" },
        tooltip: { callbacks: { afterLabel: (c) => { const b = cal.buckets[c.dataIndex]; return `n=${b.n} · SE ${b.se_bps} bps · win ${Math.round(b.win_rate * 100)}%`; } } } },
      scales: { y: { ticks: { callback: (v) => v + " bps" } }, x: { grid: { display: false }, ticks: { maxRotation: 0, autoSkip: false } } } } });
}

/* ── strategy bench ─────────────────────────────────── */
async function loadBench() {
  const box = $("#benchBox");
  try {
    const r = await api("/api/v1/bench");
    const icon = { ACTIVE: "✓", HALF: "!", PAUSED: "✕" }, cls = { ACTIVE: "ALLOW", HALF: "RESIZE", PAUSED: "BLOCK" };
    box.innerHTML = `<div class="table-wrap"><table class="log"><caption class="sr-only">Strategy Bench</caption>
      <thead><tr><th scope="col">Strategy</th><th scope="col">Grade</th><th scope="col">Drift</th><th scope="col">Edge today</th><th scope="col">Status</th><th scope="col">Why</th></tr></thead><tbody>
      ${r.rows.map((x) => `<tr><td><b>${esc(x.strategy_name)}</b> <span class="mono muted">${esc(x.symbol)}</span></td><td class="mono">${esc(x.grade)}</td>
        <td class="small">${esc(x.drift)}</td><td class="mono">${x.edge_bps > 0 ? "+" : ""}${esc(x.edge_bps)} ± ${esc(x.se_bps)} bps <span class="muted">n=${x.n_cell}</span></td>
        <td><span class="tag ${cls[x.status]}">${icon[x.status]} ${esc(x.status)}</span></td><td class="why-cell small">${esc(x.why)}</td></tr>`).join("")}
      </tbody></table></div><p class="small muted">${esc(r.rule)}</p>`;
  } catch (e) { box.innerHTML = errBox(e, "Bench unavailable"); }
}

/* ── order-book depth ───────────────────────────────── */
function drawDepth(d) {
  const el = $("#depthChart");
  if (!el || !window.Chart || !state.market || d.is_replay || state.market.symbol !== d.symbol) { if (el) el.closest(".depth").hidden = true; return; }
  const bk = state.market.book;
  if (!bk.bids.length || !bk.asks.length) { el.closest(".depth").hidden = true; return; }
  chartDefaults();
  let cb = 0, ca = 0;
  const bids = bk.bids.map(([p, q]) => ({ x: p, y: (cb += q) })).reverse();
  const asks = bk.asks.map(([p, q]) => ({ x: p, y: (ca += q) }));
  const req = d.requested.size, side = d.requested.side;
  const ann = { id: "orderLine", afterDatasetsDraw(ch) {
    const ys = ch.scales.y, xs = ch.scales.x, ctx = ch.ctx;
    [[req, "requested " + req, css("--muted")], [d.approved.size, d.approved.size ? "approved " + d.approved.size : "", css("--ink")]].forEach(([v, label, col]) => {
      if (!v) return;
      const y = ys.getPixelForValue(v);
      if (y < ys.top || y > ys.bottom) return;
      ctx.save(); ctx.strokeStyle = col; ctx.setLineDash([4, 3]); ctx.beginPath(); ctx.moveTo(xs.left, y); ctx.lineTo(xs.right, y); ctx.stroke();
      ctx.fillStyle = col; ctx.font = "11px IBM Plex Mono, monospace"; ctx.fillText(label, xs.left + 4, y - 4); ctx.restore();
    });
  } };
  if (state.charts.depth) state.charts.depth.destroy();
  state.charts.depth = new Chart(el, { type: "line", plugins: [ann],
    data: { datasets: [
      { label: "Bids (cumulative)", data: bids, stepped: true, borderColor: hexOf("--allow"), backgroundColor: fade(hexOf("--allow"), 0.2), fill: "origin", pointRadius: 0, borderWidth: side === "sell" ? 2.25 : 1.25 },
      { label: "Asks (cumulative)", data: asks, stepped: true, borderColor: hexOf("--block"), backgroundColor: fade(hexOf("--block"), 0.2), fill: "origin", pointRadius: 0, borderWidth: side === "buy" ? 2.25 : 1.25 }] },
    options: { responsive: true, maintainAspectRatio: false, parsing: false,
      plugins: { legend: { position: "bottom", align: "start" } },
      scales: { x: { type: "linear", ticks: { maxTicksLimit: 5, callback: (v) => fmt(v, 0) } },
        y: { type: "logarithmic", min: 1, title: { display: true, text: "contracts (log)" }, ticks: { callback: (v) => [1, 10, 100, 1000, 10000, 100000, 1000000].includes(v) ? v.toLocaleString() : "" } } } } });
  const visible = side === "buy" ? ca : cb;
  const share = req / visible * 100;
  $("#depthNote").textContent = `This order is ${share < 0.001 ? "< 0.001" : fmt(share, share < 1 ? 3 : 1)}% of the ${visible.toLocaleString()} contracts visible on the ${side === "buy" ? "ask" : "bid"} side (top 25 levels).`;
  el.closest(".depth").hidden = false;
}

/* ── scenarios ──────────────────────────────────────── */
async function loadScenarios() {
  try {
    const r = await api(`/api/v1/scenarios?symbol=${state.symbol}&strategy=${state.strategy}`);
    state.scenarios = r.scenarios;
    const chips = $("#scenarioChips");
    chips.innerHTML = `<button type="button" class="chip${state.scenario === "live" ? " on" : ""}" data-scn="live" aria-pressed="${state.scenario === "live"}">Live now</button>` +
      r.scenarios.map((s) => `<button type="button" class="chip${state.scenario === s.time ? " on" : ""}" data-scn="${esc(s.time)}" aria-pressed="${state.scenario === s.time}" title="Replay the hour ${esc(s.time.slice(0, 16))} UTC">${esc(s.label)}<span class="mono">${esc(s.time.slice(0, 10))}${s.move_24h_pct ? " · " + s.move_24h_pct + "%" : ""}</span></button>`).join("");
  } catch (e) { /* keep live only */ }
}

/* ── 2. alert form → 3. decision ────────────────────── */
function alertBody() {
  const num = (id, d) => { const v = parseFloat($(id).value); return Number.isFinite(v) ? v : d; };
  const body = {
    symbol: state.symbol, strategy: state.strategy, side: state.side,
    size: Math.max(1, Math.round(num("#size", 1))), leverage: Math.max(1, Math.min(200, Math.round(num("#leverage", 1)))),
    equity_usd: Math.max(1, num("#equity", 1000)), risk_pct: Math.max(0.1, num("#risk", 1)), max_slippage_bps: Math.max(0.5, num("#slip", 10)),
    mode: state.mode, vol_multiplier: state.vol, scenario: state.scenario,
  };
  const aid = $("#alertId").value.trim();
  if (aid) body.alert_id = aid;
  return body;
}

let checkSeq = 0;
async function runCheck(body, scroll = false) {
  const seq = ++checkSeq;
  const box = $("#decisionBox");
  box.setAttribute("aria-busy", "true");
  if (!state.decision) box.innerHTML = `<div class="skel block"></div>`;
  try {
    const d = await api(body.chaos ? "/api/v1/chaos" : "/api/v1/check", body.chaos ? { scenario: state.scenario } : body);
    if (seq !== checkSeq) return;
    state.decision = d;
    renderDecision(d);
    renderOrderPanel(d);
    markDone(2); markDone(3);
    if (scroll) $("#s3").scrollIntoView({ block: "start" });
    loadLog();
  } catch (e) {
    if (seq !== checkSeq) return;
    box.innerHTML = errBox(e, "Check failed") + (e.detail ? `<pre class="code">${esc(JSON.stringify(e.detail, null, 1))}</pre>` : "");
  }
  box.setAttribute("aria-busy", "false");
}

function renderDecision(d) {
  const r = d.requested, a = d.approved;
  const sizeChanged = a.size !== r.size, levChanged = a.size > 0 && a.leverage !== r.leverage;
  const binding = d.checks.find((c) => c.name === d.binding_check);
  const observe = (d.mode === "observe" || d.mode === "off") && d.computed_action !== d.action;
  const resizeOnly = d.reason_codes.includes("MODE_RESIZE_ONLY");
  const tag = d.is_replay ? `<span class="sim-tag">replay · ${esc(d.regime.time.slice(0, 16))} UTC</span>` : "";
  $("#decMeta").textContent = `${d.decision_id} · ${fmt(d.latency_ms, 1)} ms engine · ${d.config_version}`;
  const chaos = d.chaos_kind ? `<span class="sim-tag">chaos: ${esc(d.chaos_kind.replace("_", " "))}</span> ` : "";
  $("#decisionBox").innerHTML = `
    <div class="verdict ${esc(d.action)}">
      <div class="vbadge"><span class="glyph" aria-hidden="true">${GLYPH[d.action]}</span><span>${esc(d.action)}</span></div>
      <div>
        <div class="sizes">
          <div class="from"><small>Requested</small><b class="${sizeChanged || levChanged ? "" : "same"}">${r.size} @ ${r.leverage}×</b></div>
          <span class="arrow" aria-hidden="true">→</span>
          <div class="to"><small>${d.action === "BLOCK" ? "Sent to Delta" : "Approved"}</small><b>${d.action === "BLOCK" ? "nothing" : a.size + " @ " + a.leverage + "×"}</b></div>
          <div class="to"><small>Notional</small><b>${usd(a.notional_usd)}</b></div>
        </div>
        <p class="why">${chaos}${tag} ${esc(d.symbol)} ${esc(r.side)} · ${esc(d.regime.label)} · price ${esc(fmt(d.price, 1))} ${d.binding_check ? "· main reason: <b>" + esc(d.binding_check) + "</b>" : ""}</p>
      </div>
    </div>
    ${observe ? `<div class="mode-note"><b>Observe mode.</b> Sentinel would have answered <b>${esc(d.computed_action)}</b>; the original order passes through and this verdict is logged for review. This is the zero-risk way to roll Sentinel out.</div>` : ""}
    ${resizeOnly ? `<div class="mode-note"><b>Resize-only mode.</b> The full guard would BLOCK; this stage keeps a minimum ${esc(a.size)}-contract order instead.</div>` : ""}
    <div class="dec-grid">
      <div>
        <ol class="checks" aria-label="Seven pre-trade checks">
          ${d.checks.map((c) => `<li title="${esc(c.detail ? c.detail + " · " : "")}${esc(c.reason_code)} · rule: ${esc(c.rule)}">
            <span class="st ${esc(c.status)}" aria-label="${esc(c.status)}">${ST[c.status] || "?"}</span>
            <div><div class="nm">${esc(c.name)}</div><div class="sm">${esc(c.summary)}</div>
              ${c.detail ? `<div class="dt">${esc(c.detail)}</div>` : ""}<div class="code">${esc(c.reason_code)} · rule: ${esc(c.rule)}</div></div>
            <span class="ef${c.effect ? "" : " ok-tag"}">${esc(c.effect || (c.status === "pass" ? "ok" : "—"))}</span></li>`).join("")}
        </ol>
      </div>
      <div>
        <div class="receipt">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;gap:8px;flex-wrap:wrap">
            <b class="small">Decision receipt</b><span class="prov" id="provTag">rule-based</span></div>
          <p id="receiptText" ${state.lang === "hi" ? 'lang="hi"' : ""}>${esc(d.receipts[state.lang] || d.receipt)}</p>
          <button type="button" class="btn small" id="narrateBtn">${state.status && state.status.llm_configured ? "Explain in plain words (AI)" : "Explain in plain words"}</button>
          <form class="ask" id="askForm"><label class="sr-only" for="askQ">Ask Sentinel</label>
            <input id="askQ" type="text" maxlength="500" placeholder="Ask Sentinel… e.g. why was this resized?" autocomplete="off">
            <button class="btn" type="submit">Ask</button></form>
          <div class="qchips"><button type="button" class="chip" data-q="Why was this decided?">Why?</button>
            <button type="button" class="chip" data-q="What would make it ALLOW?">What would make it ALLOW?</button></div>
          <div class="ask-out" id="askOut" aria-live="polite"></div>
        </div>
        <div class="depth" hidden><h4 class="small" style="margin:14px 0 6px">Live order book · where this order would fill</h4>
          <div class="chart-wrap small-chart"><canvas id="depthChart" role="img" aria-label="Cumulative order book depth with the order size marked"></canvas></div><p class="small muted" id="depthNote"></p></div>
        <details class="adv"><summary>Audit details</summary>
          <p class="mono small">decision ${esc(d.decision_id)}<br>alert ${esc(d.alert_id)}<br>mode ${esc(d.mode)} · computed ${esc(d.computed_action)}<br>codes ${esc(d.reason_codes.join(", "))}<br>vol × ${esc(d.vol_multiplier)} · source ${esc(d.source)}<br>price source: ${esc(d.market.price_source || "")}</p>
        </details>
      </div>
    </div>`;
  drawDepth(d);
  $("#narrateBtn").addEventListener("click", () => ask(null));
  $("#askForm").addEventListener("submit", (e) => { e.preventDefault(); const q = $("#askQ").value.trim(); if (q) ask(q); });
  $$(".qchips .chip").forEach((b) => b.addEventListener("click", () => ask(b.dataset.q)));
}

async function ask(question) {
  const d = state.decision; if (!d) return;
  const out = question ? $("#askOut") : $("#receiptText");
  const prev = out.textContent;
  out.textContent = "Thinking…";
  try {
    const r = await api("/api/v1/explain", { decision_id: d.decision_id, lang: state.lang, question });
    out.textContent = r.text;
    if (state.lang === "hi") out.setAttribute("lang", "hi"); else out.removeAttribute("lang");
    const tag = $("#provTag");
    tag.textContent = r.source; tag.classList.toggle("model", r.source === "model-written");
  } catch (e) { out.textContent = prev; $("#askOut").innerHTML = errBox(e, "Explain failed"); }
}

/* ── 4. order ───────────────────────────────────────── */
function renderOrderPanel(d) {
  const box = $("#orderBox");
  const keys = state.status && state.status.api_key_configured;
  if (d.is_replay) { box.innerHTML = `<div class="empty">This was a historical replay. Replays are paper-only; choose <b>Live now</b> in step 2 to send an order.</div>`; return; }
  if (d.action === "BLOCK") {
    box.innerHTML = `<div class="err-box"><b>Blocked:</b> nothing will be sent to Delta${d.fail_closed ? ": Sentinel failed closed on a system check." : "."}</div>${whyHtml(d.explanation)}<div id="orderOverride"></div>`;
    renderOverride($("#orderOverride"), d, () => { loadDesk(); loadLog(); }); return;
  }
  box.innerHTML = `
    <div class="sizes" style="margin-bottom:12px"><div class="to"><small>Will send</small><b>${esc(d.approved.side)} ${d.approved.size} ${esc(d.symbol)}</b></div>
      <div class="to"><small>Leverage</small><b>${d.approved.leverage}×</b></div><div class="to"><small>Type</small><b>market</b></div></div>
    ${keys ? "" : `<div class="err-box"><b>No Delta API key on the server.</b> Add DELTA_API_KEY and DELTA_API_SECRET (Demo-account key) to the server's .env and restart. The button below will show Delta's exact answer.</div>`}
    <div class="actions"><button type="button" class="btn go" id="sendBtn">Send ${d.approved.size} to Delta ${esc(state.status ? state.status.order_env : "testnet")}</button>
    <span class="small muted" style="align-self:center">One alert can only ever create one order; clicking twice is safe.</span></div>
    <div id="sendOut" aria-live="polite" style="margin-top:12px"></div>`;
  $("#sendBtn").addEventListener("click", sendOrder);
}

const FIX = {
  NO_API_KEY: "Create a Demo-account API key on demo.delta.exchange (Trading permission), put it in .env and restart the server.",
  EXCHANGE_ERROR: "Check the message above. For an IP error, whitelist this machine's public Indian IP on the key; for an invalid key, make sure DELTA_ENV matches the key (Demo key → testnet).",
  DECISION_EXPIRED: "Run the alert again so the decision uses fresh market data.",
  KILL_SWITCH_ACTIVE: "Turn the kill switch off in the top bar.",
};
async function sendOrder() {
  const btn = $("#sendBtn"), out = $("#sendOut");
  btn.disabled = true; out.textContent = "Sending to Delta…";
  try {
    const r = await api("/api/v1/execute", { decision_id: state.decision.decision_id });
    if (r.idempotent) { out.innerHTML = `<div class="ok-box">${esc(r.message)}</div>`; }
    else {
      const o = r.order.order || {};
      out.innerHTML = `<div class="ok-box"><b>Delta accepted the order.</b> id <span class="mono">${esc(o.id)}</span> · state <b>${esc(o.state || r.order.status)}</b> · ${esc(o.side)} ${esc(o.size)} · avg fill ${esc(o.average_fill_price ?? "pending")} · client id <span class="mono">${esc(r.client_order_id)}</span></div>`;
      markDone(4);
    }
    loadLog();
  } catch (e) {
    out.innerHTML = errBox(e, "Delta did not accept the order") + (FIX[e.code] ? `<p class="small"><b>What to do:</b> ${esc(FIX[e.code])}</p>` : "");
    btn.disabled = false;
  }
}

/* ── 5. protect ─────────────────────────────────────── */
async function runProtect() {
  const box = $("#protectBox");
  box.innerHTML = `<div class="skel block" style="height:120px;margin-top:16px"></div>`;
  const liq = parseFloat($("#pLiq").value);
  try {
    const p = await api("/api/v1/protect", {
      symbol: state.symbol, size: Math.round(parseFloat($("#pSize").value) || 0), horizon_hours: parseFloat($("#pHorizon").value) || 24,
      risk_budget_usd: parseFloat($("#pBudget").value) || 100, liquidation_price: Number.isFinite(liq) && liq > 0 ? liq : null,
      scenario: state.scenario, vol_multiplier: state.vol, use_live_position: $("#pLive").checked,
    });
    state.plan = p; renderProtect(p); markDone(5); loadLog();
  } catch (e) { box.innerHTML = `<div style="margin-top:16px">${errBox(e, "Could not assess")}</div>`; }
}

function renderProtect(p) {
  const act = p.action === "NONE" ? "HOLD" : p.action;
  const max = Math.max(p.var95_usd, p.risk_budget_usd) * 1.15 || 1;
  const keys = state.status && state.status.api_key_configured;
  $("#protectBox").innerHTML = `
    <div class="verdict ${esc(act)}" style="margin-top:16px">
      <div class="vbadge"><span class="glyph" aria-hidden="true">${GLYPH[p.action]}</span><span>${esc(p.action)}</span></div>
      <div><div class="sizes">
        <div class="to"><small>Position</small><b>${p.position_size}</b></div>
        <div class="to"><small>Notional</small><b>${usd(p.notional_usd)}</b></div>
        ${p.hedge ? `<div class="to"><small>Reduce-only hedge</small><b>${esc(p.hedge.side)} ${p.hedge.size}</b></div><div class="to"><small>Remaining</small><b>${p.remaining_size}</b></div>` : ""}
      </div><p class="why">${p.is_replay ? '<span class="sim-tag">replay</span> ' : ""}${esc(p.position_source)} · ${esc(p.regime.label)} · σ ${fmt(p.sigma_daily * 100, 2)}%/day${p.liq_distance_sigmas !== null ? " · liquidation " + fmt(p.liq_distance_sigmas, 1) + " σ away" : ""}</p></div>
    </div>
    <div class="gauge" role="img" aria-label="95% VaR ${usd(p.var95_usd)} versus budget ${usd(p.risk_budget_usd)}">
      <div class="gauge-bar"><i class="${p.var95_usd > p.risk_budget_usd ? "over" : ""}" style="width:${(p.var95_usd / max) * 100}%"></i><em style="left:${(p.risk_budget_usd / max) * 100}%" data-label="budget ${usd(p.risk_budget_usd, 0)}"></em></div>
      <div class="gauge-legend"><span>95% VaR over ${p.horizon_hours}h: <b>${usd(p.var95_usd, 2)}</b></span><span>${p.var95_usd > p.risk_budget_usd ? "over budget by " + usd(p.var95_usd - p.risk_budget_usd, 0) : "within budget"}</span></div>
    </div>
    <p class="receipt" style="margin-top:12px" ${state.lang === "hi" ? 'lang="hi"' : ""}>${esc(p.receipts[state.lang])}</p>
    ${p.hedge && !p.is_replay ? `<div class="actions"><button type="button" class="btn hedge" id="hedgeBtn">Send reduce-only ${esc(p.hedge.side)} ${p.hedge.size}</button>
      <span class="small muted" style="align-self:center">${keys ? "Reduce-only: it can only shrink the position, never flip or grow it." : "Needs a Delta API key on the server."}</span></div><div id="hedgeOut" style="margin-top:12px"></div>` : ""}`;
  const hb = $("#hedgeBtn");
  if (hb) hb.addEventListener("click", async () => {
    hb.disabled = true; const out = $("#hedgeOut"); out.textContent = "Sending hedge…";
    try {
      const r = await api("/api/v1/hedge", { plan_id: p.plan_id });
      const o = r.order.order || {};
      out.innerHTML = `<div class="ok-box"><b>Hedge sent (reduce-only).</b> id <span class="mono">${esc(o.id)}</span> · ${esc(o.state || r.order.status)}</div>`;
    } catch (e) { out.innerHTML = errBox(e, "Hedge not sent") + (FIX[e.code] ? `<p class="small"><b>What to do:</b> ${esc(FIX[e.code])}</p>` : ""); hb.disabled = false; }
    loadLog();
  });
}

/* ── 6. value ───────────────────────────────────────── */
const SLIDERS = [
  { id: "churn_loss_pct", label: "Users quit after losing", min: 10, max: 80, step: 5, val: 50, f: (v) => v + "%" },
  { id: "harsh_churn_pct", label: "Harsher quit threshold", min: 5, max: 60, step: 5, val: 30, f: (v) => v + "%" },
  { id: "exposure", label: "Exposure (× equity)", min: 1, max: 10, step: 0.5, val: 3, f: (v) => v + "×" },
  { id: "fee_rate_pct", label: "Taker fee", min: 0.01, max: 0.1, step: 0.01, val: 0.05, f: (v) => v.toFixed(2) + "%" },
  { id: "start_capital", label: "Starting capital", min: 200, max: 5000, step: 100, val: 1000, f: (v) => "$" + v },
  { id: "bot_users", label: "Delta bot users (scale)", min: 1000, max: 100000, step: 1000, val: 10000, f: (v) => v.toLocaleString() },
];
function initSliders() {
  $("#valueSliders").innerHTML = SLIDERS.map((s) => `<label><span class="top"><span>${esc(s.label)}</span><output id="o_${s.id}" class="mono">${esc(s.f(s.val))}</output></span>
    <input type="range" id="v_${s.id}" min="${s.min}" max="${s.max}" step="${s.step}" value="${s.val}"></label>`).join("");
  const rerun = debounce(loadValue, 350);
  SLIDERS.forEach((s) => $("#v_" + s.id).addEventListener("input", (e) => { $("#o_" + s.id).textContent = s.f(parseFloat(e.target.value)); rerun(); }));
}
async function loadValue() {
  const body = { n_users: 750, seed: 7 };
  SLIDERS.forEach((s) => { const v = parseFloat($("#v_" + s.id).value); body[s.id] = s.id === "bot_users" || s.id === "start_capital" ? Math.round(v) : v; });
  try {
    const r = await api("/api/v1/value", body);
    const b = r.base, h = r.harsh;
    const kpi = (k, w, g, d, weak) => `<div class="kpi${weak ? " weak" : ""}"><div class="k">${k}</div><div class="v">${g}${w ? `<span class="was">vs ${w}</span>` : ""}</div><div class="d ${d && d.startsWith("−") ? "down" : "up"}">${d || ""}</div></div>`;
    const sgn = (x, s = "") => x === null ? "—" : (x >= 0 ? "+" : "−") + fmt(Math.abs(x), 1) + s;
    const sgnd = (x, suf) => x === null ? "—" : (x >= 0 ? "+" : "−") + fmt(Math.abs(x), 1) + suf;
    const card = (k, now, was, delta, weak) => `<div class="kpi${weak ? " weak" : ""}"><div class="k">${k}</div><div class="v">${now}${was ? `<span class="was">vs ${was}</span>` : ""}</div><div class="d ${delta && delta.startsWith("−") ? "down" : "up"}">${delta || ""}</div></div>`;
    $("#valueKpis").innerHTML =
      card("90-day survival", cu("surv", b.with.survival_90d_pct, "pct1"), b.without.survival_90d_pct + "%", sgnd(b.change.survival_pts, " pts")) +
      card("Lifetime fees per user", cu("fees", b.with.lifetime_fees_usd, "usd0"), usd(b.without.lifetime_fees_usd), sgnd(b.change.lifetime_fees_pct, "%")) +
      card("First-quarter volume", cu("vol", b.with.volume_q1_usd, "usd0"), usd(b.without.volume_q1_usd), sgnd(b.change.volume_q1_pct, "%") + " · the cost") +
      card(`Weak case · quit at ${h.assumptions.churn_loss_pct}% loss`, cu("weak", h.with.lifetime_fees_usd, "usd0"), usd(h.without.lifetime_fees_usd), sgnd(h.change.lifetime_fees_pct, "%"), true);
    let more = $("#valueMore");
    if (!more) {
      more = document.createElement("details"); more.className = "more"; more.id = "valueMore";
      $("#valueKpis").after(more);
    }
    const wasOpen = more.open;
    more.innerHTML = `<summary>More numbers <span class="muted">lifetime, platform totals, user P&amp;L</span></summary><div class="kpis">` +
      card("Expected lifetime", cu("life", b.with.expected_lifetime_quarters, "q1"), fmt(b.without.expected_lifetime_quarters, 1) + " q", sgnd(b.change.lifetime_quarters, " quarters")) +
      card("Platform lifetime fees", cu("plat", r.platform.with.lifetime_fees_usd, "usd0"), usd(r.platform.without.lifetime_fees_usd), "for " + r.platform.bot_users.toLocaleString() + " bot users") +
      card("Median user P&amp;L (quarter)", pct(b.with.median_pnl_pct), pct(b.without.median_pnl_pct), "losses shrink, not vanish", true) +
      card("Simulated users", String(b.assumptions.n_users), "", b.assumptions.strategies.length + " strategy × coin paths") + "</div>";
    more.open = wasOpen;
    runCounts($("#s6"));
    $("#valueNote").textContent = r.label + " Seed " + b.assumptions.seed + ". The guard trims first-quarter volume; fees grow only because users stay longer.";
    drawSurvival(b);
  } catch (e) { $("#valueKpis").innerHTML = errBox(e, "Value model failed"); }
}
function chartDefaults() {
  Chart.defaults.font.family = "-apple-system, BlinkMacSystemFont, 'SF Pro Text', Inter, system-ui, sans-serif";
  Chart.defaults.font.size = 11.5;
  if (reduceMotion) Chart.defaults.animation = false;
  else { Chart.defaults.animation.duration = 700; Chart.defaults.animation.easing = "easeOutQuart"; }
  Chart.defaults.scale.border.display = false;
  Chart.defaults.scale.border.dash = [2, 4];
  Chart.defaults.scale.grid.color = css("--line");
  Chart.defaults.color = css("--muted");
  Chart.defaults.borderColor = css("--line");
  const tt = Chart.defaults.plugins.tooltip;
  Object.assign(tt, { backgroundColor: "#2C2C2E", titleColor: "#FFFFFF", bodyColor: "#EBEBF5", borderColor: "transparent", borderWidth: 0,
    padding: 12, cornerRadius: 10, usePointStyle: true, boxWidth: 8, boxHeight: 8, boxPadding: 5,
    titleFont: { size: 12.5, weight: "600" }, bodyFont: { size: 12 } });
  Object.assign(Chart.defaults.plugins.legend.labels, { usePointStyle: true, pointStyle: "rect", boxWidth: 8, boxHeight: 8, padding: 14 });
  if (!state.legendPatched) {           // solid square markers even when a dataset's fill is a gradient
    const orig = Chart.defaults.plugins.legend.labels.generateLabels;
    Chart.defaults.plugins.legend.labels.generateLabels = function (chart) {
      return orig.call(this, chart).map((l) => {
        const ds = chart.data.datasets[l.datasetIndex] || {};
        const solid = typeof ds.borderColor === "string" ? ds.borderColor : l.strokeStyle;
        return { ...l, fillStyle: solid, strokeStyle: solid, lineWidth: 0 };
      });
    };
    state.legendPatched = true;
  }
}
/** Soft vertical gradient fill under a line (Matrices / Stocks style). */
function fade(hex, strength = 0.28) {
  return (ctx) => {
    const area = ctx.chart.chartArea;
    if (!area) return "transparent";
    const g = ctx.chart.ctx.createLinearGradient(0, area.top, 0, area.bottom);
    const a = Math.round(strength * 255).toString(16).padStart(2, "0");
    g.addColorStop(0, hex + a); g.addColorStop(1, hex + "00");
    return g;
  };
}
const hexOf = (v) => { const c = css(v); return /^#[0-9a-f]{6}$/i.test(c) ? c : "#5B57D9"; };

function drawSurvival(b) {
  if (!window.Chart) return;
  chartDefaults();
  const data = { labels: b.days_grid.map((d) => "day " + d), datasets: [
    { label: "With Sentinel", data: b.with.survival_curve, borderColor: hexOf("--allow"), backgroundColor: hexOf("--allow"), fill: { target: 1, above: hexOf("--allow") + "2E", below: hexOf("--block") + "2E" }, borderWidth: 2.25, pointRadius: 0, pointHoverRadius: 4, tension: .3 },
    { label: "Without (today)", data: b.without.survival_curve, borderColor: hexOf("--block"), backgroundColor: hexOf("--block"), fill: false, borderWidth: 1.75, borderDash: [5, 4], pointRadius: 0, pointHoverRadius: 4, tension: .3 }] };
  if (state.charts.surv) { state.charts.surv.data = data; state.charts.surv.update(); return; }
  state.charts.surv = new Chart($("#survivalChart"), { type: "line", data, options: { responsive: true, maintainAspectRatio: false,
    interaction: { mode: "index", intersect: false },
    plugins: { legend: { position: "bottom", align: "start" }, tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${c.parsed.y}% still trading` } },
      title: { display: true, text: "Share of bot users still trading", align: "start", color: css("--text"), padding: { bottom: 14 }, font: { family: "IBM Plex Sans, system-ui, sans-serif", size: 13, weight: "600" } } },
    scales: { y: { min: 0, max: 100, ticks: { callback: (v) => v + "%" } }, x: { ticks: { maxTicksLimit: 7 }, grid: { display: false } } } } });
}

async function loadReplay() {
  const box = $("#savedBox");
  box.innerHTML = `<div class="skel block" style="grid-column:1/-1;height:90px"></div>`;
  try {
    const notional = (parseFloat($("#equity").value) || 1000) * 3;
    const r = await api("/api/v1/replay", { symbol: state.symbol, strategy: state.strategy, notional_usd: notional });
    const sv = r.saved_you;
    const k = (t, v, d, cls = "") => `<div class="kpi"><div class="k">${t}</div><div class="v ${cls}">${v}</div><div class="d muted">${d}</div></div>`;
    box.innerHTML =
      k("“Saved you” (net, simulated)", usd(sv.net_usd), `${sv.orders_trimmed} risky orders trimmed or blocked`, sv.net_usd >= 0 ? "up" : "down") +
      k("P&L without → with", `${usd(r.without.pnl_usd)} → ${usd(r.with.pnl_usd)}`, `on ${usd(r.notional_usd)} per trade, ${r.evaluated} trades`) +
      k("Max drawdown", `${pct(r.without.max_drawdown * 100)} → ${pct(r.with.max_drawdown * 100)}`, `${r.without.trades} → ${r.with.trades} trades taken`) +
      k("Blocked trades would have made", usd(r.blocked.counterfactual_pnl_usd), `${r.blocked.count} blocked · loss avoided ${usd(sv.loss_avoided_usd)} / gains forgone ${usd(sv.gains_forgone_usd)}`);
    drawReplay(r);
  } catch (e) { box.innerHTML = errBox(e, "Replay failed"); }
}
function drawReplay(r) {
  if (!window.Chart) return;
  chartDefaults();
  const labels = r.curve.t.map((t) => new Date(t * 1000).toISOString().slice(0, 10));
  const data = { labels, datasets: [
    { label: "With Sentinel", data: r.curve.with, borderColor: hexOf("--allow"), backgroundColor: hexOf("--allow"), fill: { target: 1, above: hexOf("--allow") + "2E", below: hexOf("--block") + "2E" }, borderWidth: 2.25, pointRadius: 0, pointHoverRadius: 4, tension: .25 },
    { label: "Without", data: r.curve.without, borderColor: hexOf("--block"), backgroundColor: hexOf("--block"), fill: false, borderWidth: 1.75, borderDash: [5, 4], pointRadius: 0, pointHoverRadius: 4, tension: .25 }] };
  if (state.charts.rep) { state.charts.rep.data = data; state.charts.rep.update(); return; }
  state.charts.rep = new Chart($("#replayChart"), { type: "line", data, options: { responsive: true, maintainAspectRatio: false,
    interaction: { mode: "index", intersect: false },
    plugins: { legend: { position: "bottom", align: "start" }, tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${usd(c.parsed.y)}` } },
      title: { display: true, text: "Cumulative P&L, walk-forward (backtest, simulated)", align: "start", color: css("--text"), font: { family: "IBM Plex Sans, system-ui, sans-serif", size: 13, weight: "600" } } },
    scales: { y: { ticks: { callback: (v) => usd(v) } }, x: { ticks: { maxTicksLimit: 6 }, grid: { display: false } } } } });
}

async function loadRadar() {
  const box = $("#radarBox");
  try {
    const r = await api("/api/v1/radar");
    const ap = r.actions_pct;
    const k = (t, v, d) => `<div class="kpi"><div class="k">${t}</div><div class="v">${v}</div><div class="d muted">${d}</div></div>`;
    box.innerHTML = `<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><span class="sim-tag">simulated population · live market</span>
      <span class="small muted">Regimes now: ${Object.entries(r.regimes).map(([s, l]) => esc(s) + " " + esc(l)).join(" · ")}</span></div>
      <div class="stack" role="img" aria-label="${ap.ALLOW}% allowed, ${ap.RESIZE}% resized, ${ap.BLOCK}% blocked">
        <span class="a" style="width:${ap.ALLOW}%">${ap.ALLOW >= 8 ? "ALLOW " + ap.ALLOW + "%" : ""}</span>
        <span class="r" style="width:${ap.RESIZE}%">${ap.RESIZE >= 8 ? "RESIZE " + ap.RESIZE + "%" : ""}</span>
        <span class="b" style="width:${ap.BLOCK}%">${ap.BLOCK >= 8 ? "BLOCK " + ap.BLOCK + "%" : ""}</span></div>
      <div class="radar-grid">
        ${k("Orders checked", r.n_orders, "seed " + r.seed + " (changes daily)")}
        ${k("Leveraged exposure removed", r.exposure_removed_pct + "%", usd(r.notional_requested_usd) + " → " + usd(r.notional_approved_usd))}
        ${k("Near-liquidation orders", r.near_liquidation_orders_before + " → " + r.near_liquidation_orders_after, "liquidation within one daily move")}
        ${k("Top reasons", esc((r.top_reason_codes[0] || ["—"])[0]), r.top_reason_codes.slice(1, 3).map((x) => esc(x[0])).join(", "))}
      </div>
      <p class="small muted">Assumptions: ${Object.entries(r.assumptions).map(([a, b]) => esc(a) + ": " + esc(b)).join(" · ")}.</p>`;
  } catch (e) { box.innerHTML = errBox(e, "Radar failed"); }
}

/* ── 7. log ─────────────────────────────────────────── */
async function loadLog() {
  try {
    const rows = await api("/api/v1/log?limit=60");
    const tb = $("#logTable tbody");
    if (!rows.length) { tb.innerHTML = `<tr><td colspan="6" class="empty">No activity yet.</td></tr>`; return; }
    tb.innerHTML = rows.map((e) => {
      const t = new Date(e.time * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
      if (e.kind === "decision") return `<tr><td class="mono">${t}</td><td><span class="tag ${esc(e.action)}">${GLYPH[e.action]} ${esc(e.action)}</span>${e.computed_action !== e.action ? ` <span class="small muted">(would ${esc(e.computed_action)})</span>` : ""}<div class="small muted">${esc(e.source)}</div></td>
        <td class="mono">${esc(e.symbol)} ${esc(e.side)}</td><td class="mono">${e.requested} → ${e.approved}</td><td class="small">${esc(e.mode)}</td><td class="why-cell small">${esc(e.receipt)}</td></tr>`;
      if (e.kind === "order") return `<tr><td class="mono">${t}</td><td><span class="tag ORDER">↗ ${e.reduce_only ? "HEDGE" : "ORDER"}</span><div class="small muted">${esc(e.status)}</div></td>
        <td class="mono">${esc(e.symbol)} ${esc(e.side)}</td><td class="mono">${esc(e.size)}${e.reduce_only ? " (reduce-only)" : ""}</td><td class="small">testnet</td><td class="why-cell small mono">${e.exchange_order_id ? "Delta id " + esc(e.exchange_order_id) : esc(e.error || "")}</td></tr>`;
      return `<tr><td class="mono">${t}</td><td><span class="tag ${esc(e.action === "NONE" ? "HOLD" : e.action)}">${GLYPH[e.action] || ""} ${esc(e.action)}</span><div class="small muted">protector</div></td>
        <td class="mono">${esc(e.symbol)}</td><td class="mono">VaR ${usd(e.var95_usd)}</td><td class="small">—</td><td class="why-cell small">${esc(e.receipt)}</td></tr>`;
    }).join("");
    markDone(7);
  } catch (e) { /* keep last */ }
}


/* ── structured why + override ───────────────────────── */
function whyHtml(ex) {
  if (!ex) return "";
  const failed = ex.failed.map((f) => `<li><b>${esc(f.check)}</b>: <span class="v">${esc(f.value)}</span> · limit ${esc(f.limit)}${f.effect ? ` → <b>${esc(f.effect)}</b>` : ""}</li>`).join("");
  const fixes = ex.fixes.map((f) => `<li>${esc(f)}</li>`).join("");
  return (failed ? `<ul class="why-list">${failed}</ul>` : `<p class="small muted" style="margin:6px 0 0">All ${ex.passed.length} applicable checks passed.</p>`)
    + (fixes && ex.verdict !== "ALLOW" ? `<div class="fixes-h">To get ALLOW</div><ol class="fixes">${fixes}</ol>` : "");
}

function renderOverride(box, d, after) {
  const ex = d.explanation;
  if (!ex || !box) return;
  if (!ex.can_override) {
    box.innerHTML = d.action === "BLOCK" ? `<p class="small muted">${esc(ex.override_reason)}</p>` : "";
    return;
  }
  box.innerHTML = `<button type="button" class="btn link" data-ov-open>Override Sentinel and send the original ${esc(d.requested.size)} @ ${esc(d.requested.leverage)}×…</button>`;
  box.querySelector("[data-ov-open]").addEventListener("click", () => {
    box.innerHTML = `<div class="override-box" role="alertdialog" aria-labelledby="ovh-${esc(d.decision_id)}">
      <h4 id="ovh-${esc(d.decision_id)}">⚠ Security notice: you are overriding Sentinel</h4>
      <p>Sentinel ${d.action === "BLOCK" ? "rejected" : "reduced"} this order because:</p>
      <ul>${ex.override_risks.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>
      <p>If you continue, the <b>original order (${esc(d.requested.side)} ${esc(d.requested.size)} ${esc(d.symbol)} @ ${esc(d.requested.leverage)}×)</b> is sent to Delta on your account. Sentinel will not protect this trade, losses can exceed what Sentinel allowed, and leveraged positions can be liquidated.</p>
      <p class="small">Overrides are logged with your acknowledgement and tracked in your trade journal, so you can see later whether they helped. Limit: 5 per hour. Safety blocks (duplicate or stale alerts, missing data, kill switch, fat-finger prices) can never be overridden. This is not investment advice.</p>
      <label><input type="checkbox" data-ov-ack> I understand the risks above and take responsibility for this trade.</label>
      <label class="field" style="display:block">Type <b class="mono">OVERRIDE</b> to confirm<input type="text" data-ov-text autocomplete="off" maxlength="20"></label>
      <label class="field" style="display:block">Why are you overriding? <span class="hint">optional, saved to your journal</span><input type="text" data-ov-reason maxlength="300"></label>
      <button type="button" class="btn danger-solid" data-ov-send disabled>Send ${esc(d.requested.size)} anyway</button>
      <button type="button" class="btn small ghost" data-ov-cancel style="margin-top:6px">Keep Sentinel's decision</button>
      <div data-ov-out aria-live="polite"></div></div>`;
    const ack = box.querySelector("[data-ov-ack]"), txt = box.querySelector("[data-ov-text]"), send = box.querySelector("[data-ov-send]");
    const gate = () => { send.disabled = !(ack.checked && txt.value.trim().toUpperCase() === "OVERRIDE"); };
    ack.addEventListener("change", gate); txt.addEventListener("input", gate);
    box.querySelector("[data-ov-cancel]").addEventListener("click", () => renderOverride(box, d, after));
    send.addEventListener("click", async () => {
      send.disabled = true;
      const out = box.querySelector("[data-ov-out]");
      try {
        const r = await api("/api/v1/override", { decision_id: d.decision_id, acknowledgement: txt.value, reason: box.querySelector("[data-ov-reason]").value });
        out.innerHTML = r.idempotent ? `<p class="small">${esc(r.message)}</p>`
          : `<p class="small"><b>Override sent.</b> ${r.legs.map((l) => l.order ? `#${esc(l.order.id)} ${esc(l.order.side)} ${esc(l.order.size)} → ${esc(l.order.state)}` : esc(l.kind)).join(" · ")}. Overrides this hour: ${esc(r.override.overrides_last_hour)}/${esc(r.override.limit_per_hour)}.</p>`;
        if (after) after();
      } catch (e) { out.innerHTML = errBox(e, "Override not sent"); gate(); }
    });
  });
}

/* ── trade desk ─────────────────────────────────────── */
state.t = { side: "buy", otype: "market_order", decision: null, at: 0, equitySet: false };
const num = (id) => { const v = parseFloat($(id).value); return Number.isFinite(v) && v > 0 ? v : null; };
function markPx() { return state.market && state.market.symbol === state.symbol ? state.market.mark_price : null; }
function refPx() { return state.t.otype === "limit_order" ? (num("#tLimit") || markPx()) : markPx(); }

function ticketBody() {
  return {
    symbol: state.symbol, strategy: state.strategy, side: state.t.side,
    size: Math.max(1, Math.round(num("#tSize") || 1)), leverage: Math.max(1, Math.min(100, Math.round(num("#tLev") || 1))),
    equity_usd: num("#equity") || 1000, risk_pct: num("#risk") || 1, max_slippage_bps: num("#slip") || 10,
    mode: state.mode, order_type: state.t.otype,
    limit_price: state.t.otype === "limit_order" ? num("#tLimit") : null,
    stop_loss: num("#tSL"), take_profit: num("#tTP"),
  };
}

function updateNotional() {
  const px = markPx(), cv = state.market ? state.market.contract_value : null, n = Math.round(num("#tSize") || 0);
  $("#tNotional").textContent = px && cv && n ? `≈ ${usd(n * cv * px)} · ${fmt(n * cv, n * cv < 1 ? 3 : 2)} ${state.symbol.replace("USD", "")}` : "contracts";
}

let tSeq = 0;
const previewTicket = debounce(async () => {
  const seq = ++tSeq, box = $("#tPreview"), btn = $("#tPlace");
  const b = ticketBody();
  btn.disabled = true;
  box.innerHTML = `<span class="muted small">Sentinel is checking…</span>`;
  try {
    const d = await api("/api/v1/check", b);
    if (seq !== tSeq) return;
    state.t.decision = d; state.t.at = Date.now();
    state.decision = d; renderDecision(d); renderOrderPanel(d);
    const send = d.action === "BLOCK" ? "will send nothing to Delta"
      : `will send <b>${d.approved.size}</b> @ ${d.approved.leverage}×` + (d.reduce_size ? ` (${d.reduce_size} closes your position, reduce-only)` : "");
    box.innerHTML = `<div class="pv-top"><span class="tag ${esc(d.action)}">${GLYPH[d.action]} ${esc(d.action)}</span>
      <span>Sentinel ${send}</span></div>
      ${(() => { const ex = d.explanation, f = ex.failed.find((x) => x.code !== "MODE_OBSERVE") || ex.failed[0];
        return (f ? `<p class="pv-reason"><b>${esc(f.check)}</b> · ${esc(f.effect || f.value)}</p>` : `<p class="pv-reason">All checks passed.</p>`)
          + (ex.verdict !== "ALLOW" && ex.fixes[0] ? `<p class="pv-reason">${esc(ex.fixes[0])}</p>` : ""); })()}
      <a href="#s3">Full receipt →</a>`;
    renderOverride($("#tOverride"), d, () => { setTimeout(loadDesk, 1500); loadLog(); });
    const verb = b.side === "buy" ? "Buy" : "Sell", type = b.order_type === "limit_order" ? `Limit ${fmt(b.limit_price, 2)}` : "Market";
    btn.className = "btn place " + b.side;
    if (d.action === "BLOCK") { btn.textContent = "Blocked by Sentinel"; btn.disabled = true; }
    else {
      btn.textContent = `${verb} ${d.approved.size} ${b.symbol} · ${type}` + (d.approved.size < b.size ? ` (asked ${b.size})` : "");
      const noKey = !(state.status && state.status.api_key_configured), blocked = state.accountOk === false;
      btn.disabled = noKey || blocked;
      if (noKey) btn.textContent += " (no API key)";
      else if (blocked) btn.textContent += " (network not whitelisted)";
    }
  } catch (e) { if (seq === tSeq) box.innerHTML = errBox(e, "Check failed"); }
}, 350);

async function placeTicket() {
  const btn = $("#tPlace"), out = $("#tOut");
  if (!state.t.decision || Date.now() - state.t.at > 60000) { previewTicket(); out.textContent = "Re-checking on fresh data, press again."; return; }
  btn.disabled = true; out.textContent = "Sending to Delta…";
  try {
    const r = await api("/api/v1/execute", { decision_id: state.t.decision.decision_id });
    if (r.idempotent) out.textContent = r.message;
    else {
      const parts = r.legs.map((l) => l.kind === "position_bracket"
        ? `SL/TP on position: ${l.status === "placed" ? "placed" : esc(l.error)}`
        : `${esc(l.kind)} #${esc((l.order || {}).id)} ${esc((l.order || {}).side)} ${esc((l.order || {}).size)} → ${esc((l.order || {}).state)}`);
      out.innerHTML = `<span class="ok-box" style="display:block">Delta accepted: ${parts.join(" · ")}. Tracked in your trade journal below.</span>`;
    }
    state.t.decision = null;
    setTimeout(loadDesk, 1500); loadLog();
  } catch (e) { out.innerHTML = errBox(e, "Delta did not accept the order") + (FIX[e.code] ? `<p class="small"><b>What to do:</b> ${esc(FIX[e.code])}</p>` : ""); }
  setTimeout(previewTicket, 1600);
}

async function loadDesk() {
  try {
    const [acct, orders, journal] = await Promise.all([api("/api/v1/account"), api("/api/v1/orders/open"), api("/api/v1/journal")]);
    state.journal = journal;
    const marks = journal.marks || {}, cvs = { BTCUSD: 0.001, ETHUSD: 0.01 };
    if (!acct.api_key_configured) { $("#tAcct").textContent = "No Delta API key on the server: orders are disabled (checks still work)."; }
    else if (acct.error) { $("#tAcct").textContent = acct.error; }
    else {
      $("#tAcct").innerHTML = `Delta <b>${esc(acct.env)}</b> wallet: <b class="mono">${usd(acct.equity_usd, 2)}</b> · orders are real ${esc(acct.env)} orders`;
      if (!state.t.equitySet && acct.equity_usd) { $("#equity").value = Math.round(acct.equity_usd * 100) / 100; state.t.equitySet = true; previewTicket(); }
    }
    const pos = acct.positions || [];
    $("#posTable tbody").innerHTML = pos.length ? pos.map((p) => `<tr><td class="mono">${esc(p.symbol)}</td>
      <td class="mono ${p.size > 0 ? "long" : "short"}">${p.size > 0 ? "+" : ""}${p.size} ${p.size > 0 ? "long" : "short"}</td>
      <td class="mono">${p.entry_price ? fmt(p.entry_price, 2) : "—"}</td><td class="mono">${p.liquidation_price ? fmt(p.liquidation_price, 1) : "—"}</td>
      <td class="mono">${(() => { if (!p.entry_price || !marks[p.symbol]) return "—"; const v = (marks[p.symbol] - p.entry_price) * p.size * (cvs[p.symbol] || 0); return `<span class="${v >= 0 ? "up" : "down"}">${usd(v, 2)}</span>`; })()}</td>
      <td><div class="row-actions"><button type="button" class="btn small" data-protect="${esc(p.symbol)}" data-size="${p.size}">Protect</button>
      <button type="button" class="btn small danger" data-close="${esc(p.symbol)}" data-size="${p.size}">Close</button></div></td></tr>`).join("")
      : `<tr><td colspan="6" class="muted small">No open positions.</td></tr>`;
    $("#ordTable tbody").innerHTML = orders.length ? orders.map((o) => `<tr><td class="mono">#${esc(o.id)}<div class="small muted">${esc(o.product_symbol)}</div></td>
      <td class="mono ${o.side === "buy" ? "long" : "short"}">${esc(o.side)} ${esc(o.size)}${o.reduce_only ? " · reduce" : ""}</td>
      <td class="mono small">${esc(o.stop_order_type ? o.stop_order_type.replace("_order", "").replace("_", "-") + " " + (o.stop_price || "") : (o.order_type || "").replace("_order", "") + " " + (o.limit_price || ""))}${o.bracket_stop_loss_price ? `<div class="muted">SL ${esc(o.bracket_stop_loss_price)} · TP ${esc(o.bracket_take_profit_price || "—")}</div>` : ""}</td>
      <td><button type="button" class="btn small" data-cancel="${esc(o.id)}" data-sym="${esc(o.product_symbol)}">Cancel</button></td></tr>`).join("")
      : `<tr><td colspan="4" class="muted small">No open orders.</td></tr>`;
    const sm = journal.summary || {};
    const pnl = (v) => `<span class="${v >= 0 ? "up" : "down"}">${usd(v, 2)}</span>`;
    $("#jSummary").innerHTML = `<div>Allowed / resized<b>${(sm.allowed || 0) + (sm.resized || 0)}</b></div><div>Blocked<b>${sm.blocked || 0}</b></div>
      <div>If blocked trades were taken<b>${pnl(sm.blocked_paper_pnl || 0)}</b></div><div>Overrides (${sm.overridden || 0}) P&amp;L<b>${pnl(sm.override_pnl || 0)}</b></div>`;
    const rows = (journal.entries || []).slice(0, 5);          // latest five; the full history is in Activity
    $("#journalTable tbody").innerHTML = rows.length ? rows.map((e) => {
      const t = new Date(e.time * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
      const tag = e.status === "overridden" ? `<span class="tag OVERRIDDEN">⚠ OVERRIDDEN</span>` : `<span class="tag ${esc(e.verdict)}">${GLYPH[e.verdict]} ${esc(e.verdict)}</span>`;
      const ids = e.legs.map((l) => `#${esc(l.delta_order_id || "—")}${l.reduce_only ? " (reduce)" : ""} ${esc(l.state || "")}`).join("<br>");
      const v = e.mtm_pnl_usd !== null ? pnl(e.mtm_pnl_usd) : (e.paper_pnl_usd !== null ? `${pnl(e.paper_pnl_usd)}<div class="small muted">if taken</div>` : "—");
      return `<tr><td class="mono small">${t}</td><td class="mono"><span class="${e.side === "buy" ? "long" : "short"}">${esc(e.side)} ${esc(e.requested)}</span> ${esc(e.symbol)}<div class="small muted">${esc(e.source)}</div></td>
        <td>${tag}<div class="small muted">${esc(e.headline)}</div></td><td class="mono small">${esc(e.status)}${ids ? "<br>" + ids : ""}</td><td class="mono">${v}</td></tr>`;
    }).join("") : `<tr><td colspan="5" class="muted small">No trades yet.</td></tr>`;
  } catch (e) { $("#tAcct").textContent = e.message; }
}

function initDesk() {
  $(".bs").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-tside]"); if (!b) return;
    state.t.side = b.dataset.tside;
    $$(".bs button").forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-pressed", x === b ? "true" : "false"); });
    $("#tSL").value = ""; $("#tTP").value = ""; previewTicket();
  });
  bindSeg($(".otype"), "otype", (v) => {
    state.t.otype = v;
    $("#tLimitWrap").classList.toggle("hidden", v !== "limit_order");
    if (v === "limit_order" && !$("#tLimit").value && markPx()) $("#tLimit").value = Math.round(markPx() * 2) / 2;
    previewTicket();
  });
  $$(".qty .chip").forEach((c) => c.addEventListener("click", () => { $("#tSize").value = c.dataset.q; updateNotional(); previewTicket(); }));
  $$(".brk-chips .chip").forEach((c) => c.addEventListener("click", () => {
    const px = refPx(); if (!px) return;
    const dir = state.t.side === "buy" ? 1 : -1, round = (v) => Math.round(v * 2) / 2;
    if (c.dataset.clear) { $("#tSL").value = ""; $("#tTP").value = ""; }
    if (c.dataset.sl) $("#tSL").value = round(px * (1 - dir * c.dataset.sl / 100));
    if (c.dataset.tp) $("#tTP").value = round(px * (1 + dir * c.dataset.tp / 100));
    previewTicket();
  }));
  $$("#ticket input").forEach((i) => i.addEventListener("input", () => { updateNotional(); previewTicket(); }));
  $("#tPlace").addEventListener("click", placeTicket);
  $("#tRefresh").addEventListener("click", loadDesk);
  $("#trade").addEventListener("click", async (e) => {
    const close = e.target.closest("[data-close]"), cancel = e.target.closest("[data-cancel]"), prot = e.target.closest("[data-protect]");
    if (close) {
      const n = Math.abs(parseInt(close.dataset.size, 10));
      if (!window.confirm(`Close ${n} ${close.dataset.close} at market? This sends a reduce-only order to Delta.`)) return;
      close.disabled = true;
      try { const r = await api("/api/v1/position/close", { symbol: close.dataset.close }); $("#tOut").textContent = `Closed ${Math.abs(r.closed)} ${close.dataset.close} (reduce-only).`; }
      catch (er) { $("#tOut").innerHTML = errBox(er, "Close failed"); }
      setTimeout(loadDesk, 1500); loadLog();
    }
    if (cancel) {
      cancel.disabled = true;
      try { await api("/api/v1/orders/cancel", { symbol: cancel.dataset.sym, order_id: parseInt(cancel.dataset.cancel, 10) }); $("#tOut").textContent = `Cancelled order #${cancel.dataset.cancel}.`; }
      catch (er) { $("#tOut").innerHTML = errBox(er, "Cancel failed"); }
      setTimeout(loadDesk, 800);
    }
    if (prot) {
      state.t.protSym = prot.dataset.protect; const size = parseInt(prot.dataset.size, 10);
      const m = state.market && state.market.symbol === state.t.protSym ? state.market.mark_price : null;
      $("#protTitle").textContent = `Protect ${size > 0 ? "long" : "short"} ${Math.abs(size)} ${state.t.protSym} (Delta bracket on the whole position)`;
      if (m) { const dir = size > 0 ? 1 : -1; $("#pfSL").value = Math.round(m * (1 - dir * 0.02) * 2) / 2; $("#pfTP").value = Math.round(m * (1 + dir * 0.04) * 2) / 2; }
      $("#protForm").classList.remove("hidden");
    }
  });
  $("#pfCancel").addEventListener("click", () => $("#protForm").classList.add("hidden"));
  $("#pfSave").addEventListener("click", async () => {
    try {
      const r = await api("/api/v1/position/bracket", { symbol: state.t.protSym, stop_loss: num("#pfSL"), take_profit: num("#pfTP") });
      $("#tOut").textContent = `Protection set on Delta: SL ${r.stop_loss || "—"} · TP ${r.take_profit || "—"}.`;
      $("#protForm").classList.add("hidden");
    } catch (er) { $("#tOut").innerHTML = errBox(er, "Could not set protection"); }
    setTimeout(loadDesk, 1000);
  });
}

async function fireAlert() {
  const b = alertBody(), out = $("#fireOut");
  out.innerHTML = `<span class="muted small">Sending through the webhook handler…</span>`;
  try {
    const r = await api("/api/v1/webhook/simulate", { symbol: b.symbol + ".P", side: b.side, qty: b.size, strategy: b.strategy,
      leverage: Math.min(b.leverage, 200), equity_usd: b.equity_usd, risk_pct: b.risk_pct, mode: b.mode, execute: true });
    const ex = r.execution ? r.execution.legs.map((l) => l.order ? `#${esc(l.order.id)} ${esc(l.order.side)} ${esc(l.order.size)} ${esc(l.order.state)}` : esc(l.kind)).join(" · ")
      : r.execution_error ? `not sent: ${esc(r.execution_error.message)}` : (r.action === "BLOCK" ? "blocked, nothing sent" : "not sent");
    out.innerHTML = `<div class="${r.action === "BLOCK" ? "err-box" : "ok-box"}"><b>${esc(r.action)}</b> (mode ${esc(r.mode)}) · approved ${esc(r.approved.size)} @ ${esc(r.approved.leverage)}× · Delta: ${ex}<div class="small">${esc(r.receipt)}</div></div>`;
    setTimeout(loadDesk, 1500); loadLog();
  } catch (e) { out.innerHTML = errBox(e, "Alert failed"); }
}

/* ── misc ───────────────────────────────────────────── */
function renderTemplate() {
  const tpl = { symbol: "{{ticker}}", side: "{{strategy.order.action}}", qty: "{{strategy.order.contracts}}", trigger_time: "{{timenow}}",
    strategy: state.strategy, leverage: parseInt($("#leverage").value, 10) || 10 };
  $("#tvTemplate").textContent = JSON.stringify(tpl, null, 2);
}
function markDone(n) { const a = $(`.stepper a[href="#s${n}"]`); if (a) a.classList.add("done"); }
function initStepper() {
  const links = $$(".stepper a");
  const io = new IntersectionObserver((ents) => {
    ents.forEach((en) => { if (en.isIntersecting) links.forEach((l) => l.classList.toggle("active", l.getAttribute("href") === "#" + en.target.id)); });
  }, { rootMargin: "-30% 0px -60% 0px" });
  $$("main > section").forEach((s) => io.observe(s));
}
function rerenderCharts() {
  ["surv", "rep"].forEach((k) => { if (state.charts[k]) { state.charts[k].destroy(); state.charts[k] = null; } });
  if (state.contract) { renderContract(state.contract); drawCalib(state.contract.calibration); }
  if (state.decision) renderDecision(state.decision);
  loadValue();
  if (!$("#pane-replay").hidden) loadReplay();
  if (state.charts.main) { const c = chartColors(); state.charts.main.applyOptions({ layout: { textColor: c.text }, grid: { horzLines: { color: c.grid } } }); setSeries(); }
}

function init() {
  initTips(); initSliders(); initScanner(); initNw(); loadTicker();
  window.addEventListener("hashchange", route); route();
  bindSeg($("#chartType"), "ct", (v) => { state.chartType = v; setSeries(); });
  const autoCheck = debounce(() => runCheck(alertBody()), 400);

  bindSeg($("#sideSeg"), "side", (v) => { state.side = v; autoCheck(); });
  bindSeg($("#modeSeg"), "mode", (v) => {
    state.mode = v; autoCheck(); previewTicket();
    api("/api/v1/controls", { webhook_mode: v }).catch(() => {});   // the Trust Ladder is the webhook's stored stage
  });
  initDesk();
  $("#fireBtn").addEventListener("click", fireAlert);
  $$("#alertForm input").forEach((i) => i.addEventListener("input", () => { renderTemplate(); autoCheck(); }));
  $("#volSlider").addEventListener("input", (e) => { state.vol = parseFloat(e.target.value); $("#volOut").textContent = state.vol.toFixed(1) + "×"; autoCheck(); });
  $("#scenarioChips").addEventListener("click", (e) => {
    const b = e.target.closest(".chip"); if (!b) return;
    state.scenario = b.dataset.scn;
    $$("#scenarioChips .chip").forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-pressed", x === b ? "true" : "false"); });
    runCheck(alertBody());
  });
  $("#checkBtn").addEventListener("click", () => runCheck(alertBody(), true));
  $("#chaosBtn").addEventListener("click", () => runCheck({ chaos: true }, true));
  $("#strategy").addEventListener("change", (e) => { state.strategy = e.target.value; renderTemplate(); loadContract(); if (!$("#pane-replay").hidden) loadReplay(); if (state.decision) autoCheck(); });
  $("#symTabs").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-sym]"); if (!b) return;
    state.symbol = b.dataset.sym; state.scenario = "live";
    $$("#symTabs button").forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-selected", x === b ? "true" : "false"); });
    loadWatch();
    $("#tSym").textContent = state.symbol; $("#tLimit").value = ""; $("#tSL").value = ""; $("#tTP").value = "";
    state.live.lastTrade = null;
    loadMarket().then(() => { updateNotional(); previewTicket(); loadQuote(); connectLive(); }); loadContract(); if (!$("#pane-replay").hidden) loadReplay();
  });
  $(".top-actions .seg").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-lang]"); if (!b) return;
    state.lang = b.dataset.lang;
    $$(".top-actions .seg button").forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-pressed", x === b ? "true" : "false"); });
    if (state.decision) renderDecision(state.decision);
    if (state.plan) renderProtect(state.plan);
    if (document.body.dataset.view === "watch") loadNwBrief();
  });
  $("#themeBtn").addEventListener("click", () => {
    const t = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", t);
    try { localStorage.setItem("sentinel-theme", t); } catch (e) { /* ignore */ }
    rerenderCharts();
  });
  $("#killBtn").addEventListener("click", async () => {
    const on = $("#killBtn").getAttribute("aria-pressed") !== "true";
    try { await api("/api/v1/controls", { kill_switch: on }); } catch (e) { setBanner(e.message); }
    await loadStatus(); if (state.decision) autoCheck();
  });
  $("#protectBtn").addEventListener("click", runProtect);
  $("#logRefresh").addEventListener("click", loadLog);
  $("#copyTpl").addEventListener("click", async () => { try { await navigator.clipboard.writeText($("#tvTemplate").textContent); $("#copyTpl").textContent = "Copied"; } catch (e) { $("#copyTpl").textContent = "Select and copy manually"; } });
  $$(".tabs button").forEach((t) => t.addEventListener("click", () => {
    $$(".tabs button").forEach((x) => { x.classList.toggle("on", x === t); x.setAttribute("aria-selected", x === t ? "true" : "false"); });
    $$("#s6 [role=tabpanel]").forEach((p) => { p.hidden = p.id !== t.getAttribute("aria-controls"); });
    if (t.id === "tab-replay") loadReplay();
    if (t.id === "tab-radar") loadRadar();
    markDone(6);
  }));
  window.addEventListener("online", () => { setBanner(null); loadStatus(); });
  window.addEventListener("offline", () => setBanner("You are offline. Sentinel fails closed: nothing is sent while offline."));

  (async () => {
    await loadStatus();
    await loadMarket(); loadQuote(); connectLive(); loadContract(); loadLog(); loadValue(); loadBench();
    updateNotional(); loadDesk(); previewTicket(); loadWatch();
    if (state.status && state.status.controls) {
      const m = state.status.controls.webhook_mode;
      state.mode = m; $$("#modeSeg button").forEach((x) => { const on = x.dataset.mode === m; x.classList.toggle("on", on); x.setAttribute("aria-pressed", on ? "true" : "false"); });
    }
  })();
  setInterval(loadMarket, 30000);
  setInterval(() => { if (state.live.open) loadQuote(); }, 15000);   // stats strip + forming candle reconcile
  setInterval(loadWatch, 10000);
  setInterval(loadTicker, 5000);
  setInterval(loadDesk, 12000);
  setInterval(loadStatus, 30000);
}
document.addEventListener("DOMContentLoaded", init);
