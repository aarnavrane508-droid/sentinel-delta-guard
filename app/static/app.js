// Sentinel front end: every number on this page comes from the backend API, which computes it live.
const $ = (id) => document.getElementById(id);
const state = { symbol: "BTCUSD", side: "buy", status: null, decision: null, protect: null, charts: {} };

async function api(path, body) {
  const r = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    const msg = data.detail ? (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail)) : data.error || r.statusText;
    const e = new Error(msg); e.payload = data; throw e;
  }
  return data;
}
const fmt = (x, d = 2) => x == null || isNaN(x) ? "–" : Number(x).toLocaleString("en-US", { maximumFractionDigits: d, minimumFractionDigits: d });
const usd = (x, d = 0) => x == null ? "–" : (x < 0 ? "−$" : "$") + fmt(Math.abs(x), d);
const pct = (x, d = 1) => x == null ? "–" : (x > 0 ? "+" : "") + fmt(x * 100, d) + "%";
const big = (x) => { const a = Math.abs(x); const s = x < 0 ? "−" : ""; return a >= 1e9 ? s + "$" + fmt(a / 1e9, 2) + "B" : a >= 1e6 ? s + "$" + fmt(a / 1e6, 1) + "M" : a >= 1e3 ? s + "$" + fmt(a / 1e3, 1) + "K" : s + "$" + fmt(a, 0); };
const errBox = (e) => `<div class="err">${e.message}${e.payload && e.payload.delta_response ? "\n\nDelta said: " + JSON.stringify(e.payload.delta_response) : ""}</div>`;

// ------------------------------------------------------------------ status & market
async function loadStatus() {
  const s = await api("/api/status");
  state.status = s;
  $("statusPills").innerHTML = `
    <span class="pill ok">Market data: Delta India LIVE</span>
    <span class="pill">Orders: ${s.order_env}</span>
    <span class="pill ${s.api_key_configured ? "ok" : "warn"}">API key ${s.api_key_configured ? "connected" : "not set: orders disabled"}</span>`;
  $("symTabs").innerHTML = Object.keys(s.symbols).map((k) => `<button data-sym="${k}" class="${k === state.symbol ? "on" : ""}">${k}</button>`).join("");
  $("symTabs").querySelectorAll("button").forEach((b) => b.onclick = () => { state.symbol = b.dataset.sym; $("symTabs").querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b)); refreshAll(); });
  $("strategy").innerHTML = Object.entries(s.strategies).map(([k, v]) => `<option value="${k}">${v}</option>`).join("");
  const url = location.origin + s.webhook_path;
  $("webhookUrl").textContent = url;
  $("webhookCurl").textContent = `curl -X POST ${url} -H "Content-Type: application/json" \\\n  -d '{"symbol":"BTCUSD","side":"buy","size":10,"leverage":10,"strategy":"ema_21_55","equity_usd":1000,"alert_id":"tv-001"}'\n\nTradingView alert message:\n{"symbol":"{{ticker}}","side":"{{strategy.order.action}}","size":{{strategy.order.contracts}},"strategy":"ema_21_55","alert_id":"{{timenow}}"}`;
}

async function loadMarket() {
  try {
    const m = await api(`/api/market/${state.symbol}`);
    const spread = (m.best_ask / m.best_bid - 1) * 1e4;
    const r = m.regime;
    const vcol = ["ok", "amber", "bad"][r.vol_t];
    $("mStats").innerHTML = `
      <div class="mstat"><div class="k">${m.symbol} mark</div><div class="v">$${fmt(m.mark_price, 1)}</div></div>
      <div class="mstat"><div class="k">24h</div><div class="v ${m.change_24h_pct >= 0 ? "ok" : "bad"}">${m.change_24h_pct >= 0 ? "+" : ""}${fmt(m.change_24h_pct, 2)}%</div></div>
      <div class="mstat"><div class="k">Funding / 8h</div><div class="v">${fmt(m.funding_rate_pct_8h, 4)}%</div></div>
      <div class="mstat"><div class="k">Open interest</div><div class="v">${big(m.open_interest_usd)}</div></div>
      <div class="mstat"><div class="k">Spread</div><div class="v">${fmt(spread, 2)} bps</div></div>
      <div class="mstat"><div class="k">Daily volatility</div><div class="v">${fmt(r.vol_daily_pct, 2)}%</div></div>
      <div class="mstat"><div class="k">Regime Radar</div><div class="v ${vcol}">${r.label}</div></div>`;
    drawMini(m.candles);
  } catch (e) { $("mStats").innerHTML = errBox(e); }
}

function drawMini(c) {
  const el = $("miniChart");
  if (!window.LightweightCharts) return;
  if (!state.charts.mini) {
    state.charts.mini = LightweightCharts.createChart(el, { height: 110, layout: { background: { color: "transparent" }, textColor: "#9aa8c1" },
      grid: { vertLines: { visible: false }, horzLines: { color: "#1a2740" } }, rightPriceScale: { borderVisible: false }, timeScale: { borderVisible: false, timeVisible: true } });
    state.charts.series = state.charts.mini.addCandlestickSeries({ upColor: "#16c784", downColor: "#ef4444", borderVisible: false, wickUpColor: "#16c784", wickDownColor: "#ef4444" });
  }
  state.charts.series.setData(c);
  state.charts.mini.timeScale().fitContent();
}

// ------------------------------------------------------------------ 1. contract
async function loadContract() {
  $("contractBox").innerHTML = `<div class="loading">Backtesting ${$("strategy").selectedOptions[0]?.text || ""} on Delta ${state.symbol} history…</div>`;
  try {
    const c = await api(`/api/contract/${state.symbol}/${$("strategy").value}`);
    const live = await api(`/api/market/${state.symbol}`);
    const cur = live.regime.cell;
    const bt = c.backtest, wf = c.walk_forward, d = c.drift;
    const heat = c.edge_map.map((row, v) => `<div class="h">${row[0].vol}</div>` + row.map((x, e) => {
      const b = x.bps, col = b == null ? "#1a2740" : b > 50 ? "#0f9d6b" : b > 0 ? "#0e5f47" : b > -50 ? "#7a2a2a" : "#b33434";
      return `<div class="${v * 3 + e === cur ? "cur" : ""}" style="background:${col}" title="${x.n} trades">${b == null ? "–" : (b > 0 ? "+" : "") + Math.round(b)}<br><span class="small" style="opacity:.75">${x.n} tr</span></div>`;
    }).join("")).join("");
    const dcol = d.mode === 1 ? "var(--green)" : d.mode === 0.5 ? "var(--amber)" : "var(--red)";
    $("contractBox").innerHTML = `
      <div class="flex">
        <div class="grade g-${c.grade.grade}">${c.grade.grade}</div>
        <div><b>Go-live grade ${c.grade.grade}</b><div class="small muted">Probability the edge is real after testing ${Object.keys(state.status.strategies).length} variants: ${fmt(c.grade.prob_edge_real * 100, 0)}% (t = ${c.grade.t_stat}). ${bt.trades} trades, ${c.history.from.slice(0, 10)} → ${c.history.to.slice(0, 10)}.</div></div>
      </div>
      <div class="kpis">
        <div class="kpi"><div class="v ${bt.total_return >= 0 ? "ok" : "bad"}">${pct(bt.total_return, 0)}</div><div class="k">Backtest return (every alert)</div></div>
        <div class="kpi"><div class="v bad">${pct(bt.max_drawdown, 0)}</div><div class="k">Max drawdown</div></div>
        <div class="kpi"><div class="v">${fmt(bt.win_rate * 100, 0)}%</div><div class="k">Win rate</div></div>
        <div class="kpi"><div class="v">${bt.profit_factor ? fmt(bt.profit_factor, 2) : "–"}</div><div class="k">Profit factor</div></div>
      </div>
      <h3>Regime edge map <span class="muted small">(avg bps per trade · cyan box = market right now)</span></h3>
      <div class="heat"><div></div><div class="h">Choppy</div><div class="h">Mixed</div><div class="h">Trending</div>${heat}</div>
      <h3>Drift monitor</h3>
      <div class="small"><b style="color:${dcol}">${d.status}</b>: CUSUM at ${fmt(d.cusum * 100, 0)}% of its limit. Last ${d.live_window_days} days: ${d.live_trades} trades averaging ${d.live_mean_trade == null ? "–" : pct(d.live_mean_trade, 2)} vs the contract's ${pct(d.contract_mean_trade, 2)}.</div>
      <div class="bar"><div style="width:${Math.min(100, d.cusum * 100)}%;background:${dcol}"></div></div>
      <h3>Walk-forward: every alert vs through Sentinel <span class="muted small">(${wf.from} → ${wf.to}, no look-ahead)</span></h3>
      <canvas id="eqChart" height="150"></canvas>
      <div class="small muted">Max drawdown ${pct(wf.baseline.max_drawdown, 0)} → <b class="ok">${pct(wf.sentinel.max_drawdown, 0)}</b> · return ${pct(wf.baseline.total_return, 0)} → <b>${pct(wf.sentinel.total_return, 0)}</b> · ${wf.blocked} blocked, ${wf.resized} half-sized. Blocked trades averaged ${pct(wf.avg_ret_blocked, 2)}; allowed trades ${pct(wf.avg_ret_allowed, 2)}.</div>`;
    if (state.charts.eq) state.charts.eq.destroy();
    state.charts.eq = new Chart($("eqChart"), { type: "line", data: { labels: wf.curve.t, datasets: [
      { label: "Trading Bot today (every alert)", data: wf.curve.baseline, borderColor: "#ef4444", pointRadius: 0, borderWidth: 1.5 },
      { label: "Through Sentinel", data: wf.curve.sentinel, borderColor: "#16c784", pointRadius: 0, borderWidth: 2 }] },
      options: { plugins: { legend: { labels: { color: "#9aa8c1", boxWidth: 12 } } }, scales: { x: { ticks: { color: "#9aa8c1", maxTicksLimit: 6 }, grid: { display: false } }, y: { ticks: { color: "#9aa8c1" }, grid: { color: "#1a2740" } } } } });
    loadScenarios();
  } catch (e) { $("contractBox").innerHTML = errBox(e); }
}

async function loadScenarios() {
  try {
    const s = await api(`/api/scenarios/${state.symbol}/${$("strategy").value}`);
    const opts = `<option value="live">Live now (Delta real-time)</option>` +
      `<optgroup label="Replay a market event">${s.events.map((e) => `<option value="${e.time}">${e.label}</option>`).join("")}</optgroup>` +
      `<optgroup label="Replay the latest hour of each regime">${s.cells.map((c) => `<option value="${c.time}">${c.label} · ${c.time.slice(0, 16).replace("T", " ")} UTC</option>`).join("")}</optgroup>`;
    const keep = $("scenario").value, keepP = $("pScenario").value;
    $("scenario").innerHTML = opts; $("pScenario").innerHTML = opts;
    if ([...$("scenario").options].some((o) => o.value === keep)) $("scenario").value = keep;
    if ([...$("pScenario").options].some((o) => o.value === keepP)) $("pScenario").value = keepP;
  } catch (e) { /* scenarios are optional */ }
}

// ------------------------------------------------------------------ 2. check
$("sideSeg").querySelectorAll("button").forEach((b) => b.onclick = () => {
  state.side = b.dataset.side; $("sideSeg").querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
});

$("alertForm").onsubmit = async (ev) => {
  ev.preventDefault();
  $("checkBtn").disabled = true; $("checkBtn").textContent = "Checking against live Delta data…";
  try {
    const body = { symbol: state.symbol, strategy: $("strategy").value, side: state.side, size: +$("size").value, leverage: +$("leverage").value,
      equity_usd: +$("equity").value, risk_pct: +$("risk").value, max_slippage_bps: +$("slip").value, scenario: $("scenario").value,
      alert_id: $("alertId").value || null, alert_age_sec: +$("alertAge").value || 0 };
    const d = await api("/api/check", body);
    state.decision = d;
    renderDecision(d);
    loadLog();
  } catch (e) { $("decisionBox").innerHTML = errBox(e); }
  $("checkBtn").disabled = false; $("checkBtn").textContent = "Run Sentinel check";
};

function renderDecision(d) {
  const rq = d.requested, ap = d.approved;
  const rows = d.checks.map((c) => `<tr><td><span class="st ${c.status}">${c.status.toUpperCase()}</span></td><td><b>${c.name}</b><div class="muted">${c.detail || ""}</div></td><td>${c.value}<div class="muted">${c.rule}</div></td><td>${c.effect || ""}</td></tr>`).join("");
  const sig = d.strategy_signal === 0 ? "flat" : d.strategy_signal > 0 ? "long" : "short";
  const agrees = (d.strategy_signal > 0 && rq.side === "buy") || (d.strategy_signal < 0 && rq.side === "sell");
  $("decisionBox").innerHTML = `
    <div class="receipt">
      <div class="head"><div><b>Trade receipt #${d.id}</b> <span class="muted small">· ${d.symbol} · ${d.strategy_name} · ${d.scenario === "live" ? "live" : "replay " + d.scenario.slice(0, 16)} · decided in ${d.latency_ms} ms</span></div><span class="chip ${d.decision}">${d.decision}</span></div>
      <div class="cmp">
        <div class="box"><div class="small muted">Requested</div><b>${rq.side.toUpperCase()} ${rq.size}</b> contracts @ ${rq.leverage}×<div class="small muted">${usd(rq.notional_usd)} notional</div></div>
        <div class="arrow">→</div>
        <div class="box"><div class="small muted">Sentinel approved</div><b class="${d.decision === "BLOCK" ? "bad" : d.decision === "RESIZE" ? "amber" : "ok"}">${ap.size ? ap.side.toUpperCase() + " " + ap.size : "nothing"}</b>${ap.size ? " contracts @ " + ap.leverage + "×" : ""}<div class="small muted">${usd(ap.notional_usd)} notional</div></div>
      </div>
      <div class="why"><b>Why:</b> ${d.explanation}</div>
      <div class="small muted">Price ${fmt(d.price, 1)} (${d.price_source}) · Regime: <b>${d.regime.label}</b> · daily σ ${fmt(d.regime.vol_daily_pct, 2)}% · the strategy itself is currently <b>${sig}</b>${d.strategy_signal !== 0 && !agrees ? " (this alert goes against it)" : ""}.</div>
      <table><thead><tr><th></th><th>Check</th><th>Measured</th><th>Effect</th></tr></thead><tbody>${rows}</tbody></table>
    </div>`;
  const live = d.scenario === "live", keys = state.status.api_key_configured;
  $("sendBtn").disabled = !(live && keys && ap.size > 0);
  $("overrideBtn").disabled = !(live && keys && d.decision !== "ALLOW");
  $("sendBtn").textContent = ap.size > 0 ? `Send ${ap.side.toUpperCase()} ${ap.size} @ ${ap.leverage}× to Delta` : "Nothing to send (blocked)";
  $("execHint").innerHTML = !live ? "Replay scenarios are paper only. Switch to <b>Live now</b> to send real orders." :
    !keys ? "No Delta API key is configured on this server, so sending is disabled. Add DELTA_API_KEY / DELTA_API_SECRET." :
    "Sentinel sends only what it approved: the resized size and leverage. You can override it, and the override is logged.";
  $("execBox").innerHTML = "";
}

// ------------------------------------------------------------------ 3. execute
async function execute(override) {
  const d = state.decision; if (!d) return;
  $("sendBtn").disabled = true; $("overrideBtn").disabled = true;
  $("execBox").innerHTML = `<div class="loading">Sending to Delta (${state.status.order_env})…</div>`;
  try {
    const r = await api("/api/execute", { decision_id: d.id, override });
    const o = r.steps.find((s) => s.step === "place_order").delta_response;
    $("execBox").innerHTML = `<div class="receipt"><div class="head"><b class="ok">Order accepted by Delta</b><span class="chip ALLOW">${(o.state || "").toUpperCase()}</span></div>
      <table><tr><td>Order id</td><td><b>${o.id}</b></td></tr><tr><td>Side / size</td><td>${o.side} ${o.size} ${o.product_symbol}</td></tr>
      <tr><td>Leverage set</td><td>${r.executed.leverage}×</td></tr><tr><td>Average fill</td><td>${o.average_fill_price || "–"}</td></tr>
      <tr><td>Environment</td><td>${r.executed.env}</td></tr><tr><td>Override</td><td>${override ? "yes, the trader overrode Sentinel" : "no, Sentinel's approved order"}</td></tr></table></div>`;
    loadLog();
  } catch (e) { $("execBox").innerHTML = errBox(e); }
}
$("sendBtn").onclick = () => execute(false);
$("overrideBtn").onclick = () => { if (confirm("Send the ORIGINAL order, ignoring Sentinel? This is logged.")) execute(true); };

// ------------------------------------------------------------------ 4. protect
$("loadPosBtn").onclick = async () => {
  try {
    const a = await api("/api/account");
    if (!a.api_key_configured) { $("posList").innerHTML = `<div class="err">No Delta API key configured on this server. Enter a position manually.</div>`; return; }
    if (!a.positions.length) { $("posList").innerHTML = `<p class="muted">No open positions on your Delta account (${a.env}). Send an order in step 3 first, or enter one manually.</p>`; return; }
    $("posList").innerHTML = `<table><tr><th>Symbol</th><th>Size</th><th>Entry</th><th>Liq. price</th><th>uPnL</th><th></th></tr>` +
      a.positions.map((p, i) => `<tr><td>${p.symbol}</td><td>${p.size}</td><td>${fmt(p.entry_price, 1)}</td><td>${fmt(p.liquidation_price, 1)}</td><td>${p.unrealized_pnl ?? "–"}</td><td><button class="ghost" data-i="${i}">Use</button></td></tr>`).join("") + `</table>`;
    $("posList").querySelectorAll("button").forEach((b) => b.onclick = () => {
      const p = a.positions[+b.dataset.i]; state.livePos = p; $("pSize").value = p.size; $("pScenario").value = "live";
      if (p.symbol !== state.symbol && state.status.symbols[p.symbol]) { state.symbol = p.symbol; refreshAll(); }
    });
  } catch (e) { $("posList").innerHTML = errBox(e); }
};

$("protectBtn").onclick = async () => {
  try {
    const lp = state.livePos && state.livePos.symbol === state.symbol && +$("pSize").value === state.livePos.size ? state.livePos : null;
    const r = await api("/api/protect", { symbol: state.symbol, strategy: $("strategy").value, size: +$("pSize").value, horizon_hours: +$("pHorizon").value,
      risk_limit_usd: +$("pLimit").value, scenario: $("pScenario").value, entry_price: lp?.entry_price, liquidation_price: lp?.liquidation_price });
    state.protect = r;
    const h = r.hedge;
    const canSend = h && r.scenario === "live" && state.status.api_key_configured && lp;
    $("protectBox").innerHTML = `<div class="receipt">
      <div class="head"><b>Position check #${r.id}</b><span class="chip ${r.decision}">${r.decision}</span></div>
      <div class="kpis">
        <div class="kpi"><div class="v">${usd(r.notional_usd)}</div><div class="k">${r.side} notional</div></div>
        <div class="kpi"><div class="v ${r.var95_usd > r.risk_limit_usd ? "bad" : "ok"}">${usd(r.var95_usd)}</div><div class="k">1-in-20 loss over ${r.horizon_hours}h</div></div>
        <div class="kpi"><div class="v">${usd(r.risk_limit_usd)}</div><div class="k">Your limit</div></div>
        <div class="kpi"><div class="v">${fmt(r.sigma_hourly_pct, 3)}%</div><div class="k">Hourly σ (EWMA, regime-adjusted)</div></div>
      </div>
      <div class="why"><b>Why:</b> ${r.explanation}</div>
      ${h ? `<div class="btnrow"><button class="primary" id="hedgeBtn" ${canSend ? "" : "disabled"}>Send hedge: reduce-only ${h.side.toUpperCase()} ${h.size}</button></div>
      <div class="small muted">${canSend ? "Sends a reduce-only market order to Delta." : "To send it, load a real open position from your Delta account (live scenario)."}</div>` : ""}
      <div id="hedgeRes"></div></div>`;
    if (h && $("hedgeBtn")) $("hedgeBtn").onclick = async () => {
      $("hedgeBtn").disabled = true;
      try { const x = await api("/api/hedge", { protect_id: r.id }); $("hedgeRes").innerHTML = `<p class="ok">Hedge accepted by Delta: order ${x.delta_response.id} (${x.delta_response.state}).</p>`; loadLog(); }
      catch (e) { $("hedgeRes").innerHTML = errBox(e); }
    };
    loadLog();
  } catch (e) { $("protectBox").innerHTML = errBox(e); }
};

// ------------------------------------------------------------------ 5. value
async function loadValue() {
  $("valueBox").innerHTML = `<div class="loading">Simulating cohorts on Delta history…</div>`;
  try {
    const v = await api("/api/value", { bot_users: +$("vUsers").value, start_capital: +$("vCap").value, exposure: +$("vExp").value,
      churn_loss_pct: +$("vChurn").value, fee_rate_pct: +$("vFee").value });
    const a = v.per_trader.today, b = v.per_trader.sentinel, p = v.platform, as = v.per_trader.assumptions;
    const dp = p.delta_pct;
    $("valueBox").innerHTML = `
      <div class="kpis">
        <div class="kpi"><div class="v">${fmt(a.survival_pct, 0)}% → <span class="ok">${fmt(b.survival_pct, 0)}%</span></div><div class="k">Bot users still trading after 90 days</div></div>
        <div class="kpi"><div class="v">${fmt(a.expected_lifetime_quarters, 1)} → <span class="ok">${fmt(b.expected_lifetime_quarters, 1)}</span></div><div class="k">Expected lifetime (quarters)</div></div>
        <div class="kpi"><div class="v">${usd(a.lifetime_fees_usd)} → <span class="${b.lifetime_fees_usd >= a.lifetime_fees_usd ? "ok" : "bad"}">${usd(b.lifetime_fees_usd)}</span></div><div class="k">Lifetime fees per bot user</div></div>
        <div class="kpi"><div class="v">${fmt(a.median_pnl_pct, 0)}% → <span class="ok">${fmt(b.median_pnl_pct, 0)}%</span></div><div class="k">Median trader P&L over 90 days</div></div>
      </div>
      <div class="grid" style="padding:0">
        <div><canvas id="valChart" height="170"></canvas></div>
        <div>
          <h3>For ${fmt(+$("vUsers").value, 0)} Trading Bot users</h3>
          <table>
            <tr><th></th><th>Today</th><th>With Sentinel</th><th>Change</th></tr>
            <tr><td>Still active after a quarter</td><td>${fmt(p.today.still_active_after_quarter, 0)}</td><td>${fmt(p.sentinel.still_active_after_quarter, 0)}</td><td class="ok">+${fmt(p.delta.still_active_after_quarter, 0)}</td></tr>
            <tr><td>Volume in the first quarter</td><td>${big(p.today.quarterly_volume_usd)}</td><td>${big(p.sentinel.quarterly_volume_usd)}</td><td class="${dp.quarterly_volume_usd >= 0 ? "ok" : "bad"}">${fmt(dp.quarterly_volume_usd, 0)}%</td></tr>
            <tr><td>Lifetime trading volume</td><td>${big(p.today.lifetime_volume_usd)}</td><td>${big(p.sentinel.lifetime_volume_usd)}</td><td class="${dp.lifetime_volume_usd >= 0 ? "ok" : "bad"}">${dp.lifetime_volume_usd >= 0 ? "+" : ""}${fmt(dp.lifetime_volume_usd, 0)}%</td></tr>
            <tr><td><b>Lifetime fee revenue for Delta</b></td><td>${big(p.today.lifetime_fees_usd)}</td><td><b>${big(p.sentinel.lifetime_fees_usd)}</b></td><td class="${dp.lifetime_fees_usd >= 0 ? "ok" : "bad"}"><b>${dp.lifetime_fees_usd >= 0 ? "+" : ""}${fmt(dp.lifetime_fees_usd, 0)}%</b></td></tr>
          </table>
          <p class="small muted">Sentinel trims volume in the first quarter (it blocks and shrinks bad trades), but users stop blowing up their accounts, so they stay for many more quarters. ${as.cohorts} simulated users across ${as.strategies.length} strategies; a user who survives a quarter is assumed to keep trading, so lifetime = 1 ÷ quarterly churn.</p>
        </div>
      </div>`;
    if (state.charts.val) state.charts.val.destroy();
    state.charts.val = new Chart($("valChart"), { type: "bar", data: { labels: ["Survive 90 days (%)", "Active days (of 90)", "Lifetime fees / user ($)"],
      datasets: [{ label: "Today", data: [a.survival_pct, a.avg_active_days, a.lifetime_fees_usd], backgroundColor: "#ef4444" },
                 { label: "With Sentinel", data: [b.survival_pct, b.avg_active_days, b.lifetime_fees_usd], backgroundColor: "#16c784" }] },
      options: { plugins: { legend: { labels: { color: "#9aa8c1" } } }, scales: { x: { ticks: { color: "#9aa8c1" }, grid: { display: false } }, y: { ticks: { color: "#9aa8c1" }, grid: { color: "#1a2740" } } } } });
  } catch (e) { $("valueBox").innerHTML = errBox(e); }
}
$("valueBtn").onclick = loadValue;

// ------------------------------------------------------------------ 6. log
async function loadLog() {
  try {
    const l = await api("/api/log");
    if (!l.length) { $("logBox").innerHTML = `<p class="muted">No activity yet. Run a check above or send a TradingView alert to the webhook.</p>`; return; }
    $("logBox").innerHTML = `<table><tr><th>Time</th><th>Type</th><th>Source</th><th>Market</th><th>Detail</th><th>Result</th></tr>` + l.map((e) => {
      const t = new Date(e.time * 1000).toLocaleTimeString();
      if (e.kind === "decision") return `<tr><td>${t}</td><td>Check</td><td>${e.source}</td><td>${e.symbol} · ${e.regime}${e.scenario !== "live" ? " (replay)" : ""}</td>
        <td>${e.side.toUpperCase()} ${e.requested.size} @ ${e.requested.leverage}× → ${e.approved.size} @ ${e.approved.leverage}×</td>
        <td><span class="chip ${e.decision}" style="font-size:10px;padding:1px 8px">${e.decision}</span>${e.paper_pnl_usd != null ? ` <span class="small ${e.paper_pnl_usd < 0 ? "ok" : "bad"}">paper P&L since block: ${usd(e.paper_pnl_usd, 2)}</span>` : ""}</td></tr>`;
      if (e.kind === "order") return `<tr><td>${t}</td><td>Delta order</td><td>${e.override ? "override" : "Sentinel"}</td><td>${e.symbol}</td><td>${e.side.toUpperCase()} ${e.size}${e.reduce_only ? " (reduce-only hedge)" : " @ " + e.leverage + "×"}</td><td>#${e.order_id} ${e.state || ""}</td></tr>`;
      return `<tr><td>${t}</td><td>Position check</td><td>web</td><td>${e.symbol}</td><td>1-in-20 loss ${usd(e.var95_usd)}</td><td><span class="chip ${e.decision}" style="font-size:10px;padding:1px 8px">${e.decision}</span></td></tr>`;
    }).join("") + `</table>`;
  } catch (e) { $("logBox").innerHTML = errBox(e); }
}

// ------------------------------------------------------------------ boot
function refreshAll() { loadMarket(); loadContract(); }
$("strategy").onchange = loadContract;
(async () => {
  try { await loadStatus(); } catch (e) { document.body.insertAdjacentHTML("afterbegin", errBox(e)); return; }
  refreshAll(); loadValue(); loadLog();
  setInterval(loadMarket, 15000); setInterval(loadLog, 15000);
})();
