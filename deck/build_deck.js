// Builds the Round-1 6-slide deck for the Delta Exchange x Techfest Algo Trading Innovation Challenge.
// Run from a directory where pptxgenjs, react, react-dom, react-icons and sharp are installed:
//   NODE_PATH=<that dir>/node_modules node deck/build_deck.js
const path = require("path");
const pptxgen = require("pptxgenjs");
const React = require("react");
const ReactDOMServer = require("react-dom/server");
const sharp = require("sharp");
const fa = require("react-icons/fa");
const { applyTheme } = require(process.env.PPTX_SKILL + "/scripts/apply_theme.js");

const OUT = path.join(__dirname, "Sentinel_DeltaExchange_Techfest_Round1.pptx");

// ---------- theme ----------
const HEX = {
  bg: "0B1220", panel: "131D31", panel2: "1A2740", line: "2A3A5A",
  text: "E8EEF8", muted: "9AA8C1", cyan: "22D3EE",
  green: "16C784", amber: "F5A524", red: "EF4444", violet: "A78BFA",
};
const THEME = {
  name: "Sentinel Dark",
  headFontFace: "Calibri", bodyFontFace: "Calibri",
  colors: {
    dk1: HEX.bg, lt1: HEX.text, dk2: HEX.panel, lt2: HEX.muted,
    accent1: HEX.cyan, accent2: HEX.green, accent3: HEX.amber, accent4: HEX.red,
    accent5: HEX.violet, accent6: HEX.panel2, hlink: HEX.cyan, folHlink: HEX.violet,
  },
};

const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE"; // 13.333 x 7.5
pres.theme = { headFontFace: THEME.headFontFace, bodyFontFace: THEME.bodyFontFace };
pres.title = "Sentinel - AI guard-rail for Delta Exchange Trading Bot + Algo Builder";
pres.subject = "Delta Exchange x Techfest 2026-27 - Round 1 submission";
const C = pres.SchemeColor;
// scheme aliases
const S = {
  bg: C.text1, text: C.background1, panel: C.text2, muted: C.background2,
  cyan: C.accent1, green: C.accent2, amber: C.accent3, red: C.accent4, violet: C.accent5, panel2: C.accent6,
};

const W = 13.333, M = 0.5;

pres.defineSlideMaster({
  title: "CONTENT",
  background: { color: S.bg },
  objects: [
    { placeholder: { options: { name: "kicker", type: "body", x: M, y: 0.28, w: 9, h: 0.3, fontSize: 11, bold: true,
        color: S.cyan, charSpacing: 2, margin: 0, valign: "middle" }, text: "" } },
    { placeholder: { options: { name: "title", type: "title", x: M, y: 0.58, w: W - 2 * M, h: 0.72, fontSize: 26, bold: true,
        color: S.text, margin: 0, valign: "middle", align: "left", fontFace: "Calibri" }, text: "" } },
    { text: { text: "SENTINEL  ·  Delta Exchange × Techfest 2026-27  ·  The Algo Trading Innovation Challenge  ·  Round 1",
        options: { x: M, y: 7.08, w: 10, h: 0.25, fontSize: 9, color: S.muted, margin: 0 } } },
  ],
  slideNumber: { x: W - M - 0.6, y: 7.08, w: 0.6, h: 0.25, fontSize: 9, color: S.muted, align: "right" },
});

// ---------- helpers ----------
async function icon(name, hex, size = 256) {
  const svg = ReactDOMServer.renderToStaticMarkup(React.createElement(fa[name], { color: "#" + hex, size }));
  const buf = await sharp(Buffer.from(svg)).resize(size, size).png().toBuffer();
  return "image/png;base64," + buf.toString("base64");
}
let objN = 0;
const oid = (p) => `${p}-${++objN}`;
function card(slide, x, y, w, h, fill = S.panel, extra = {}) {
  slide.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y, w, h, rectRadius: 0.08, fill: { color: fill },
    line: { color: HEX.line, width: 0.75 }, objectName: oid("card"), ...extra });
}
function txt(slide, text, opt) {
  slide.addText(text, { isTextBox: true, margin: 0, color: S.text, fontSize: 13, valign: "top", objectName: oid("txt"), ...opt });
}
async function iconCircle(slide, name, x, y, d, colorScheme, colorHex) {
  slide.addShape(pres.shapes.OVAL, { x, y, w: d, h: d, fill: { color: colorScheme, transparency: 80 }, line: { color: colorScheme, width: 1 }, objectName: oid("iconbg") });
  const pad = d * 0.25;
  slide.addImage({ data: await icon(name, colorHex), x: x + pad, y: y + pad, w: d - 2 * pad, h: d - 2 * pad, altText: name.replace(/^Fa/, "") + " icon", objectName: oid("icon") });
}
function chip(slide, label, x, y, w, color) {
  slide.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y, w, h: 0.3, rectRadius: 0.15, fill: { color, transparency: 78 }, line: { color, width: 1 }, objectName: oid("chip") });
  txt(slide, label, { x, y, w, h: 0.3, fontSize: 10.5, bold: true, color, align: "center", valign: "middle" });
}
function bullets(items, size = 12.5, color = S.text, gap = 4) {
  return items.map((it, i) => {
    const runs = Array.isArray(it) ? it : [{ text: it }];
    return runs.map((r, j) => ({ text: r.text, options: { fontSize: size, color: r.color || color, bold: !!r.bold,
      bullet: j === 0 ? { indent: 12 } : undefined, breakLine: j === runs.length - 1 && i < items.length - 1,
      paraSpaceAfter: gap } }));
  }).flat();
}
function flowBox(slide, label, x, y, w, h, color, sub) {
  slide.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y, w, h, rectRadius: 0.06, fill: { color: S.panel2 }, line: { color, width: 1 }, objectName: oid("flow") });
  txt(slide, sub ? [{ text: label, options: { bold: true, fontSize: 11.5, color: S.text, breakLine: true } },
                    { text: sub, options: { fontSize: 10, color: S.muted } }]
                 : label, { x: x + 0.06, y, w: w - 0.12, h, fontSize: 11.5, bold: !sub, align: "center", valign: "middle" });
}
function arrow(slide, x1, y1, x2, y2, color = HEX.muted) {
  slide.addShape(pres.shapes.LINE, { x: Math.min(x1, x2), y: Math.min(y1, y2), w: Math.abs(x2 - x1) || 0.001, h: Math.abs(y2 - y1) || 0.001,
    flipV: y2 < y1, line: { color, width: 1.25, endArrowType: "triangle" }, objectName: oid("arrow") });
}

(async () => {
  // =====================================================================
  // SLIDE 1 — Selected Feature(s) & Product Understanding
  // =====================================================================
  pres.addSection({ title: "1 · Features & product understanding" });
  let s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "1 · Features & product understanding" });
  s.addText("01 · SELECTED FEATURES & PRODUCT UNDERSTANDING", { placeholder: "kicker" });
  s.addText([{ text: "SENTINEL", options: { color: S.cyan } },
             { text: " — an AI guard-rail between a strategy's signal and the order it sends" }], { placeholder: "title" });
  txt(s, "Team SuperOX  ·  Team ID: TM-5C50B34F38E  ·  Competition ID: ATI-17440DE5D84E  ·  Leader: Ronit Raheja  ·  Features: Trading Bot + Algo Builder",
      { x: M, y: 1.3, w: 12.3, h: 0.28, fontSize: 11.5, color: S.muted, italic: true });

  // two feature cards
  const fx = [M, 4.75], fw = 4.0, fy = 1.75, fh = 4.0;
  const feats = [
    { icon: "FaRobot", col: S.cyan, hex: HEX.cyan, name: "Trading Bot", tag: "Automate TradingView strategies via webhooks",
      steps: ["TradingView alert", "Webhook JSON\n(symbol · side · qty · strategy-id)", "Delta executes 24/7", "Email confirm / error"],
      help: ["No-code automation of any Pine strategy or indicator alert", "Instant 24/7 orders on BTC/ETH futures & options", "2FA-protected, encrypted webhook URL"] },
    { icon: "FaFlask", col: S.violet, hex: HEX.violet, name: "Algo Builder", tag: "Create, backtest and paper trade strategies",
      steps: ["Create strategy", "Backtest on Delta history", "Paper trade", "Deploy live"],
      help: ["Test ideas on Delta's own history before risking capital", "Paper trading / testnet for a risk-free dry run", "Idea to live bot without building infrastructure"] },
  ];
  for (let i = 0; i < 2; i++) {
    const f = feats[i], x = fx[i];
    card(s, x, fy, fw, fh);
    await iconCircle(s, f.icon, x + 0.25, fy + 0.22, 0.6, f.col, f.hex);
    txt(s, f.name, { x: x + 1.0, y: fy + 0.2, w: fw - 1.2, h: 0.35, fontSize: 17, bold: true });
    txt(s, f.tag, { x: x + 1.0, y: fy + 0.55, w: fw - 1.2, h: 0.3, fontSize: 11, color: S.muted });
    txt(s, "TODAY'S WORKFLOW", { x: x + 0.25, y: fy + 1.0, w: 3, h: 0.22, fontSize: 9.5, bold: true, color: f.col, charSpacing: 1 });
    f.steps.forEach((st, k) => {
      const by = fy + 1.25 + k * 0.38;
      s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: x + 0.25, y: by, w: fw - 0.5, h: 0.31, rectRadius: 0.05, fill: { color: S.panel2 }, line: { color: HEX.line, width: 0.5 }, objectName: oid("step") });
      txt(s, `${k + 1}   ${st.replace("\n", " ")}`, { x: x + 0.38, y: by, w: fw - 0.7, h: 0.31, fontSize: 11, valign: "middle" });
    });
    txt(s, "HOW IT HELPS F&O TRADERS", { x: x + 0.25, y: fy + 2.82, w: 3.5, h: 0.22, fontSize: 9.5, bold: true, color: f.col, charSpacing: 1 });
    txt(s, bullets(f.help, 10.5, S.text, 1), { x: x + 0.25, y: fy + 3.06, w: fw - 0.45, h: 0.9 });
  }

  // why column
  const wx = 9.0, ww = W - M - wx;
  card(s, wx, fy, ww, fh, S.panel2);
  txt(s, "WHY THESE TWO", { x: wx + 0.25, y: fy + 0.2, w: ww - 0.5, h: 0.25, fontSize: 10, bold: true, color: S.amber, charSpacing: 1 });
  txt(s, bullets([
    [{ text: "They are the two ends of the lifecycle: ", bold: true }, { text: "Algo Builder is where a strategy is proven; Trading Bot is where it spends real margin." }],
    [{ text: "The biggest losses happen in the hand-off: ", bold: true }, { text: "once live, no Delta tool checks the strategy against the evidence that justified it." }],
    [{ text: "Trading Bot is the widest on-ramp: ", bold: true }, { text: "any TradingView user can automate in minutes, which also means untested logic reaches live F&O markets fastest." }],
    [{ text: "Data already exists: ", bold: true }, { text: "Trade Data + APIs supply everything Sentinel needs (tick history, order book, funding, options chain)." }],
  ], 11.5, S.text, 6), { x: wx + 0.25, y: fy + 0.52, w: ww - 0.45, h: fh - 0.7 });

  // bottom insight bar
  card(s, M, 5.98, W - 2 * M, 0.9, S.panel);
  await iconCircle(s, "FaUnlink", M + 0.2, 6.13, 0.6, S.amber, HEX.amber);
  txt(s, [{ text: "Product insight:  ", options: { bold: true, color: S.amber } },
          { text: "Both features stop at execution. The backtest's assumptions (regime, costs, win-rate, drawdown) are never carried into the live bot, and the bot never asks whether an alert still makes sense in today's market. Sentinel joins the two." }],
      { x: M + 1.0, y: 6.03, w: W - 2 * M - 1.2, h: 0.8, fontSize: 12, valign: "middle" });
  s.addNotes("Slide 1. We picked Trading Bot and Algo Builder as one unified solution. Trading Bot: TradingView alert -> webhook JSON -> Delta executes -> email confirmation. Algo Builder: create -> backtest -> paper -> live. The gap sits in the hand-off between the two.");

  // =====================================================================
  // SLIDE 2 — Problem Identification & Product Gap
  // =====================================================================
  pres.addSection({ title: "2 · Problem & product gap" });
  s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "2 · Problem & product gap" });
  s.addText("02 · PROBLEM IDENTIFICATION & PRODUCT GAP", { placeholder: "kicker" });
  s.addText("Bots trade blindly: nothing checks if the market still fits the backtest", { placeholder: "title" });

  const gaps = [
    { i: "FaEyeSlash", c: S.red, h: HEX.red, t: "Blind execution", d: "Every webhook alert becomes an order, whatever the volatility regime, spread, funding, expiry window or distance to liquidation." },
    { i: "FaUnlink", c: S.amber, h: HEX.amber, t: "Backtest ≠ live, and nobody is watching", d: "A strategy's backtest expectations are not carried into live trading. Decay is noticed only after the drawdown, by the trader." },
    { i: "FaClock", c: S.violet, h: HEX.violet, t: "Feedback arrives too late", d: "Errors and fills come back by email after the order. There is no pre-trade check and no way to pause on a bad context." },
    { i: "FaBrain", c: S.cyan, h: HEX.cyan, t: "No 'why' for any trade", d: "Traders can't see why a bot traded or lost. Options make it worse: daily expiries, gamma and IV crush are invisible to chart alerts." },
  ];
  const gx0 = M, gw = 3.55, gh = 1.55;
  for (let k = 0; k < 4; k++) {
    const g = gaps[k], x = gx0 + (k % 2) * (gw + 0.2), y = 1.5 + Math.floor(k / 2) * (gh + 0.2);
    card(s, x, y, gw, gh);
    await iconCircle(s, g.i, x + 0.2, y + 0.2, 0.5, g.c, g.h);
    txt(s, g.t, { x: x + 0.85, y: y + 0.2, w: gw - 1.0, h: 0.5, fontSize: 13.5, bold: true, valign: "middle" });
    txt(s, g.d, { x: x + 0.2, y: y + 0.78, w: gw - 0.4, h: gh - 0.85, fontSize: 11 });
  }
  // own evidence + heatmap
  const ey = 5.0, eh = 1.9;
  card(s, M, ey, 7.3, eh, S.panel2);
  txt(s, "OUR EVIDENCE · DELTA EXCHANGE INDIA DATA (1h perps, Jun-2024 → Nov-2026, 0.07%/side cost)", { x: M + 0.2, y: ey + 0.15, w: 6.9, h: 0.25, fontSize: 9.5, bold: true, color: S.cyan, charSpacing: 1 });
  txt(s, bullets([
    [{ text: "8 / 8 ", bold: true, color: S.red }, { text: "common TradingView strategies (EMA, Donchian, Supertrend × BTC/ETH) lost money executing every alert; max drawdown 34–83%." }],
    [{ text: "Edge is regime-dependent: ", bold: true }, { text: "one ETH EMA bot makes +220 bps/trade in calm trends, −210 bps in high-vol trends (→)." }],
    [{ text: "The signal isn't the main problem; ", bold: true, color: S.cyan }, { text: "context-blind execution is." }],
  ], 10.5, S.text, 3), { x: M + 0.2, y: ey + 0.45, w: 4.25, h: eh - 0.5 });
  // heatmap table (ETH EMA 21/55, bps per trade)
  const hm = [[72.4, 101.1, 220.2], [-107.1, -49.3, 31.4], [20.2, -139.2, -210.0]];
  const hc = (v) => v > 50 ? HEX.green : v > 0 ? "0E7A55" : v > -100 ? "9A2F2F" : HEX.red;
  const hdr = (t) => ({ text: t, options: { fontSize: 9, bold: true, color: HEX.muted, align: "center", fill: { color: HEX.panel2 } } });
  const rowsHM = [[hdr(""), hdr("Choppy"), hdr("Mixed"), hdr("Trend")]];
  ["Low vol", "Mid vol", "High vol"].forEach((r, i) => rowsHM.push([hdr(r), ...hm[i].map(v => ({ text: (v > 0 ? "+" : "") + v.toFixed(0),
    options: { fontSize: 10.5, bold: true, color: "FFFFFF", align: "center", valign: "middle", fill: { color: hc(v) } } }))]));
  s.addTable(rowsHM, { x: 5.0, y: ey + 0.48, w: 2.6, colW: [0.74, 0.62, 0.62, 0.62], rowH: 0.26, border: { type: "solid", pt: 1, color: HEX.panel2 }, objectName: "heatmap" });
  txt(s, "bps / trade by regime", { x: 5.0, y: ey + 1.55, w: 2.6, h: 0.2, fontSize: 9, color: S.muted, align: "center" });

  // industry evidence column
  const ix = 8.15, iw = W - M - ix;
  card(s, ix, 1.5, iw, 5.4);
  txt(s, "87.7%", { x: ix + 0.25, y: 1.6, w: iw - 0.5, h: 0.85, fontSize: 48, bold: true, color: S.red });
  txt(s, "of individual equity-derivatives traders made net losses in FY26 (SEBI). Options drove 92% of the ₹91,685 cr aggregate loss.",
      { x: ix + 0.25, y: 2.45, w: iw - 0.5, h: 0.75, fontSize: 11.5 });
  txt(s, "WHY BACKTESTS DON'T PROTECT TRADERS", { x: ix + 0.25, y: 3.3, w: iw - 0.5, h: 0.22, fontSize: 9.5, bold: true, color: S.amber, charSpacing: 1 });
  txt(s, bullets([
    [{ text: "888 live algos (Quantopian): ", bold: true }, { text: "backtest Sharpe had very weak correlation with out-of-sample results, and the gap grew with the number of backtests run." }],
    [{ text: "215 bank strategies: ", bold: true }, { text: "median Sharpe fell 73% from backtest to live; only 8.4% held up." }],
    [{ text: "Crypto F&O amplifies it: ", bold: true }, { text: "24/7 markets, up to 100–200× leverage and daily expiries punish a stale strategy within hours." }],
  ], 11, S.text, 4), { x: ix + 0.25, y: 3.56, w: iw - 0.45, h: 2.6 });
  txt(s, "Sources: SEBI PR 50/2026 (via TaxGuru); Wiecki et al. 2016, 'All that Glitters Is Not Gold'; Suhonen, Lennkh & Perez 2017; our walk-forward test (repo: sentinel/).",
      { x: ix + 0.25, y: 6.22, w: iw - 0.45, h: 0.6, fontSize: 8.5, color: S.muted, italic: true });
  s.addNotes("Slide 2. Four gaps: blind execution, backtest-live disconnect, late feedback, no explainability. Evidence: SEBI FY26 87.7%, Quantopian 888-algo study, 215-strategy study, and our own test on Delta India data: all 8 common TradingView strategies lost money when every alert was executed, and edge varies strongly by regime.");

  // =====================================================================
  // SLIDE 3 — Proposed AI-Assisted Innovation
  // =====================================================================
  pres.addSection({ title: "3 · Proposed innovation" });
  s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "3 · Proposed innovation" });
  s.addText("03 · PROPOSED AI-ASSISTED INNOVATION", { placeholder: "kicker" });
  s.addText("Sentinel: an AI co-pilot that can make a trade safer, but never riskier", { placeholder: "title" });

  const mods = [
    { i: "FaFileContract", c: S.violet, h: HEX.violet, k: "A · in Algo Builder", t: "Health Contract",
      d: "At deploy time, auto-builds the strategy's fingerprint from its backtest: expected return per trade, hit-rate, hold time, slippage, a regime edge map, plus an overfit score (Deflated Sharpe, PBO). Gives a go-live readiness grade." },
    { i: "FaSatelliteDish", c: S.cyan, h: HEX.cyan, k: "B · shared service", t: "Regime Radar",
      d: "Classifies the live market every minute (HMM + Bayesian online change-point) on vol, trend efficiency, funding, OI, basis and IV term-structure/skew from Delta feeds." },
    { i: "FaShieldAlt", c: S.green, h: HEX.green, k: "C · in Trading Bot", t: "Pre-Trade Guard",
      d: "Scores every webhook in < 100 ms: the contract's expectancy in today's regime (empirical-Bayes) + hard checks (liquidation distance, depth, duplicate/stale alert, expiry-gamma window)." },
    { i: "FaHeartbeat", c: S.amber, h: HEX.amber, k: "D · live monitor", t: "Drift Monitor",
      d: "CUSUM / SPRT tests live results against the contract. On a breach: 100% → 50% size → paper (shadow) → pause. Resumes on its own when shadow trades recover." },
  ];
  const mw = (W - 2 * M - 3 * 0.2) / 4, my = 1.5, mh = 2.25;
  for (let k = 0; k < 4; k++) {
    const m = mods[k], x = M + k * (mw + 0.2);
    card(s, x, my, mw, mh);
    await iconCircle(s, m.i, x + 0.2, my + 0.2, 0.55, m.c, m.h);
    txt(s, m.k.toUpperCase(), { x: x + 0.88, y: my + 0.2, w: mw - 1.0, h: 0.22, fontSize: 9, bold: true, color: m.c, charSpacing: 1 });
    txt(s, m.t, { x: x + 0.88, y: my + 0.42, w: mw - 1.0, h: 0.35, fontSize: 15, bold: true });
    txt(s, m.d, { x: x + 0.2, y: my + 0.9, w: mw - 0.4, h: mh - 1.0, fontSize: 10.5 });
  }
  // decisions strip
  const dy = 3.95;
  txt(s, "EVERY ALERT GETS ONE OF FIVE DECISIONS, WITH A TRADE RECEIPT:", { x: M, y: dy, w: 6.2, h: 0.3, fontSize: 10, bold: true, color: S.muted, charSpacing: 1, valign: "middle" });
  [["ALLOW", S.green], ["RESIZE", S.amber], ["DELAY", S.violet], ["BLOCK", S.red], ["ASK ME", S.cyan]].forEach(([l, c], k) => chip(s, l, 6.75 + k * 1.24, dy, 1.1, c));

  // differentiation table
  const ty = 4.45;
  const yes = (t = "✓") => ({ text: t, options: { color: HEX.green, bold: true, align: "center" } });
  const no = (t = "✗") => ({ text: t, options: { color: HEX.red, bold: true, align: "center" } });
  const part = (t) => ({ text: t, options: { color: HEX.amber, bold: true, align: "center" } });
  const th = (t, al = "center") => ({ text: t, options: { bold: true, color: HEX.muted, fontSize: 9.5, align: al, fill: { color: HEX.panel2 } } });
  const rowLbl = (t, b) => ({ text: t, options: { bold: !!b, color: b ? HEX.cyan : HEX.text, align: "left" } });
  s.addTable([
    [th("What makes it different", "left"), th("Sits in execution path"), th("Live per-strategy contract"), th("Explains each decision"), th("Auto de-risk")],
    [rowLbl("Delta Trading Bot / Algo Builder today"), no(), no(), no(), no()],
    [rowLbl("Signal & research tools (TrendSpider, LuxAlgo, Kavout, TakeProfit)"), no(), no(), part("signals only"), no()],
    [rowLbl("Sentinel", true), yes(), yes(), yes(), yes()],
  ], { x: M, y: ty, w: 7.6, colW: [3.2, 1.1, 1.1, 1.1, 1.1], rowH: 0.36, fontSize: 10.5, color: HEX.text, valign: "middle",
       fill: { color: HEX.panel }, border: { type: "solid", pt: 0.75, color: HEX.line }, objectName: "diff-table" });

  // guardrails card
  const gx = 8.35, gwid = W - M - gx;
  card(s, gx, ty, gwid, 2.05, S.panel2);
  txt(s, "GUARDRAILS FOR WHEN THE AI IS WRONG", { x: gx + 0.2, y: ty + 0.12, w: gwid - 0.4, h: 0.22, fontSize: 9.5, bold: true, color: S.green, charSpacing: 1 });
  txt(s, bullets([
    [{ text: "Asymmetric authority: ", bold: true }, { text: "can only shrink, delay or block. It never sizes up or invents a trade." }],
    [{ text: "Hard limits beat the model; ", bold: true }, { text: "on a timeout it falls back to the rules-only path." }],
    [{ text: "Shadow mode first, one-tap override, ", bold: true }, { text: "and every blocked trade is paper-tracked, so its cost is visible." }],
    [{ text: "The LLM only explains; ", bold: true }, { text: "statistical models decide." }],
  ], 10.5, S.text, 2), { x: gx + 0.2, y: ty + 0.38, w: gwid - 0.35, h: 1.55 });
  txt(s, "Deliberately not natural-language strategy creation, backtesting or signal generation (on Delta's roadmap). Sentinel governs any strategy, from Algo Builder, TradingView or the API.",
      { x: M, y: 6.5, w: 7.6, h: 0.45, fontSize: 9.5, color: S.muted, italic: true });
  s.addNotes("Slide 3. Four AI modules: Health Contract (Algo Builder), Regime Radar, Pre-Trade Guard (Trading Bot), Drift Monitor. Five decisions with a trade receipt. Differentiation: it sits in the execution path with a per-strategy live contract. Guardrails: asymmetric authority, hard-limit precedence, fallback, shadow mode, override, LLM explains only.");

  // =====================================================================
  // SLIDE 4 — Real-World Trading Use Case
  // =====================================================================
  pres.addSection({ title: "4 · Use case" });
  s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "4 · Use case" });
  s.addText("04 · REAL-WORLD TRADING USE CASE", { placeholder: "kicker" });
  s.addText("Use case: Riya's ETH-perp TradingView bot, with Sentinel in the loop", { placeholder: "title" });

  const steps = [
    ["Connect", "Pastes her TradingView webhook into Trading Bot and switches on Sentinel. Algo Builder backtests the strategy on Delta Trade Data and issues a Health Contract.", S.violet],
    ["Read the grade", "'Grade C. Edge only in calm or trending markets; loses in high-vol chop. Overfit risk: medium.' She sets max size to 2 lots and turns on ASK ME for options.", S.violet],
    ["Shadow 2 weeks", "Sentinel paper-tracks every decision beside her live bot, showing which alerts it would have blocked and the P&L saved or forgone. She builds trust before she delegates.", S.cyan],
    ["Live: 9 Apr 2025, 21:00 UTC", "A long alert fires in a tariff-headline whipsaw. Regime Radar reads high-vol and mixed trend. The Guard BLOCKS it and sends a receipt to her phone (right).", S.red],
    ["Drift breach", "After a losing streak, CUSUM crosses its limit. Size drops to 50%, then paper. Push alert: 'Strategy out-of-contract: review or override?'", S.amber],
    ["Weekly review", "A ledger of avoided losses vs forgone profit, and why. One tap retunes in Algo Builder or re-enables live.", S.green],
  ];
  const sx = M, sw = 7.35, sy = 1.5, sh = 0.86;
  steps.forEach(([t, d, c], k) => {
    const y = sy + k * sh;
    s.addShape(pres.shapes.OVAL, { x: sx, y: y + 0.08, w: 0.42, h: 0.42, fill: { color: c, transparency: 75 }, line: { color: c, width: 1.25 }, objectName: oid("stepdot") });
    txt(s, String(k + 1), { x: sx, y: y + 0.08, w: 0.42, h: 0.42, fontSize: 13, bold: true, color: c, align: "center", valign: "middle" });
    if (k < steps.length - 1) s.addShape(pres.shapes.LINE, { x: sx + 0.21, y: y + 0.52, w: 0.001, h: sh - 0.46, line: { color: HEX.line, width: 1.25 }, objectName: oid("stepline") });
    txt(s, [{ text: t + "   ", options: { bold: true, fontSize: 12.5, color: S.text } }, { text: d, options: { fontSize: 11, color: S.text } }],
        { x: sx + 0.6, y: y + 0.04, w: sw - 0.6, h: sh - 0.06 });
  });

  // trade receipt mock (real data from our walk-forward test)
  const rx = 8.25, rw = W - M - rx, ry = 1.5, rh = 4.45;
  card(s, rx, ry, rw, rh, S.panel2, { shadow: { type: "outer", color: "000000", opacity: 0.45, blur: 10, offset: 3, angle: 90 } });
  await iconCircle(s, "FaReceipt", rx + 0.2, ry + 0.18, 0.45, S.cyan, HEX.cyan);
  txt(s, "Sentinel · Trade Receipt #139", { x: rx + 0.75, y: ry + 0.18, w: rw - 2.2, h: 0.45, fontSize: 13, bold: true, valign: "middle" });
  chip(s, "BLOCKED", rx + rw - 1.35, ry + 0.25, 1.15, S.red);
  const rrows = [
    ["Alert", "ETHUSD perp · LONG · EMA 21/55 cross"],
    ["Time", "09-Apr-2025 21:00 UTC · ETH ≈ $1,671"],
    ["Regime now", "High volatility · mixed trend (cell 7/9)"],
    ["Contract memory", "22 past trades in this regime: avg −1.39% (all regimes: −0.40%)"],
    ["Expected edge", "−0.99% ± 0.79% per trade → below −1 SE"],
    ["Checks", "Liq. distance OK · depth OK · not a duplicate"],
  ];
  rrows.forEach(([k, v], i) => {
    const y = ry + 0.8 + i * 0.44;
    txt(s, k, { x: rx + 0.25, y, w: 1.35, h: 0.4, fontSize: 10, bold: true, color: S.muted, valign: "middle" });
    txt(s, v, { x: rx + 1.6, y, w: rw - 1.8, h: 0.4, fontSize: 10.5, valign: "middle" });
  });
  card(s, rx + 0.2, ry + 3.5, rw - 0.4, 0.78, S.panel);
  txt(s, [{ text: "Why, in plain words: ", options: { bold: true, color: S.cyan } },
          { text: "'Your strategy has lost money in 2 of every 3 trades in markets like this one. I paper-tracked the trade instead. Tap to override.'" }],
      { x: rx + 0.32, y: ry + 3.53, w: rw - 0.64, h: 0.72, fontSize: 10.5, valign: "middle" });
  txt(s, [{ text: "Actual outcome of the blocked trade: ", options: { color: S.muted } }, { text: "−9.26% ", options: { bold: true, color: S.red } },
          { text: "(real Delta data, walk-forward: no future information used).", options: { color: S.muted } }],
      { x: rx, y: ry + rh + 0.08, w: rw, h: 0.45, fontSize: 10, italic: true });
  // before / after
  card(s, M, 6.7 - 0.12, W - 2 * M, 0.42, S.panel);
  txt(s, [{ text: "Before: ", options: { bold: true, color: S.red } }, { text: "alert → order → email → find the damage at month-end.     " },
          { text: "After: ", options: { bold: true, color: S.green } }, { text: "alert → context check (< 100 ms) → sized order + receipt → drift alarm before the drawdown." }],
      { x: M + 0.2, y: 6.58, w: W - 2 * M - 0.4, h: 0.42, fontSize: 11.5, valign: "middle" });
  s.addNotes("Slide 4. User journey: connect, read the Health Contract grade, shadow mode, live block with receipt, drift breach and de-risk, weekly ledger. The receipt numbers are real: trade #139 of our ETH EMA 21/55 walk-forward test on Delta India data. Blocked; it would have lost 9.26%. ");

  // =====================================================================
  // SLIDE 5 — Technical Approach & Feasibility
  // =====================================================================
  pres.addSection({ title: "5 · Technical approach" });
  s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "5 · Technical approach" });
  s.addText("05 · TECHNICAL APPROACH & FEASIBILITY", { placeholder: "kicker" });
  s.addText("Plugs into Delta's existing webhook path and public market data", { placeholder: "title" });

  // architecture diagram
  const ay = 1.5, ah = 3.2;
  card(s, M, ay, W - 2 * M, ah, S.panel);
  // column 1: sources
  const c1 = M + 0.2, bw1 = 1.85, bh = 0.52;
  txt(s, "SIGNAL SOURCES", { x: c1, y: ay + 0.12, w: bw1, h: 0.2, fontSize: 9, bold: true, color: S.muted, charSpacing: 1 });
  [["TradingView webhook", S.cyan], ["Algo Builder bot", S.violet], ["API / ccxt orders", S.muted]].forEach(([l, c], k) => flowBox(s, l, c1, ay + 0.45 + k * 0.68, bw1, bh, c));
  // column 2: gateway
  const c2 = c1 + bw1 + 0.4, bw2 = 1.75;
  flowBox(s, "Sentinel Gateway", c2, ay + 1.08, bw2, 0.8, S.green, "auth · dedupe · stale-alert filter");
  for (let k = 0; k < 3; k++) arrow(s, c1 + bw1, ay + 0.71 + k * 0.68, c2, ay + 1.48);
  // column 3: models
  const c3 = c2 + bw2 + 0.4, bw3 = 2.25;
  txt(s, "AI / DECISION LAYER", { x: c3, y: ay + 0.12, w: bw3, h: 0.2, fontSize: 9, bold: true, color: S.muted, charSpacing: 1 });
  [["Regime Radar", "HMM + BOCPD", S.cyan], ["Contract expectancy", "empirical-Bayes + GBM meta-label", S.violet],
   ["Risk rules engine", "deterministic hard limits", S.red], ["Drift Monitor", "CUSUM / SPRT", S.amber]].forEach(([l, sub, c], k) =>
    flowBox(s, l, c3, ay + 0.36 + k * 0.6, bw3, 0.52, c, sub));
  arrow(s, c2 + bw2, ay + 1.48, c3, ay + 1.48);
  // column 4: decision
  const c4 = c3 + bw3 + 0.4, bw4 = 1.6;
  flowBox(s, "Decision", c4, ay + 0.95, bw4, 1.05, S.green, "allow · resize · delay · block · ask");
  arrow(s, c3 + bw3, ay + 1.48, c4, ay + 1.48);
  // column 5: outputs
  const c5 = c4 + bw4 + 0.4, bw5 = W - M - 0.2 - c5;
  [["Delta Order API", S.green], ["Receipt store + LLM explainer", S.cyan], ["App push · Algo Builder", S.violet]].forEach(([l, c], k) => {
    flowBox(s, l, c5, ay + 0.45 + k * 0.68, bw5, bh, c);
    arrow(s, c4 + bw4, ay + 1.48, c5, ay + 0.71 + k * 0.68);
  });
  // data bus
  flowBox(s, "Feature store ← Delta WebSocket (L2 book, trades, mark/index, funding, OI, options chain IV & Greeks) + Trade Data history + account margin & positions",
          c1, ay + ah - 0.5, W - M - 0.2 - c1, 0.38, S.muted);

  // three columns below
  const cy = 4.88, chh = 2.02, cw = (W - 2 * M - 2 * 0.2) / 3;
  const cols = [
    ["DATA, MODELS & COMPONENTS", S.cyan, [
      [{ text: "Data: ", bold: true }, { text: "Delta Trade Data (OHLCV/ticks), WebSocket book & trades, funding, OI, options IV/Greeks, account margin." }],
      [{ text: "Models: ", bold: true }, { text: "Gaussian HMM + BOCPD (regime), empirical-Bayes cell expectancy + LightGBM meta-labeling, CUSUM/SPRT (drift), DSR/PBO (overfit), SHAP + LLM (explain)." }],
      [{ text: "Stack: ", bold: true }, { text: "Python/FastAPI on the webhook path, Redis features, Kafka events, Postgres receipt log." }],
    ]],
    ["HOW IT FITS DELTA'S ECOSYSTEM", S.green, [
      [{ text: "Trading Bot: ", bold: true }, { text: "one hook between webhook receipt and order placement. No change for TradingView users." }],
      [{ text: "Algo Builder: ", bold: true }, { text: "the backtest emits the Health Contract; drift alerts deep-link back to retune." }],
      [{ text: "Reuses ", bold: true }, { text: "existing APIs, testnet (for shadow mode) and API Copilot (as receipt explainer)." }],
    ]],
    ["DEPENDENCIES, CHALLENGES, LIMITS", S.amber, [
      [{ text: "Needs ", bold: true }, { text: "an internal pre-order hook, a latency budget of under 100 ms, and position/margin access." }],
      [{ text: "Sparse regimes: ", bold: true }, { text: "few trades per cell, handled with shrinkage and pooling across similar strategies." }],
      [{ text: "Limits: ", bold: true }, { text: "it lags sudden news shocks, false blocks cost profit (always reported), and it guarantees no returns." }],
    ]],
  ];
  for (let k = 0; k < 3; k++) {
    const [h, c, items] = cols[k], x = M + k * (cw + 0.2);
    card(s, x, cy, cw, chh);
    txt(s, h, { x: x + 0.2, y: cy + 0.14, w: cw - 0.4, h: 0.22, fontSize: 9.5, bold: true, color: c, charSpacing: 1 });
    txt(s, bullets(items, 10.5, S.text, 3), { x: x + 0.2, y: cy + 0.42, w: cw - 0.35, h: chh - 0.5 });
  }
  s.addNotes("Slide 5. Architecture: signal sources -> Sentinel gateway -> AI decision layer (Regime Radar, contract expectancy, risk rules, drift monitor) -> decision -> Delta order API, receipt store, app push. The feature store is fed by Delta WebSocket and Trade Data. Feasibility: the PoC already runs on Delta's public candles API.");

  // =====================================================================
  // SLIDE 6 — Expected Impact & Value
  // =====================================================================
  pres.addSection({ title: "6 · Impact & value" });
  s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "6 · Impact & value" });
  s.addText("06 · EXPECTED IMPACT & VALUE", { placeholder: "kicker" });
  s.addText("PoC on real Delta data: smaller drawdowns on every strategy we tested", { placeholder: "title" });

  // chart: max drawdown baseline vs sentinel
  const labels = ["BTC EMA21/55", "BTC EMA50/200", "BTC Donchian", "BTC Supertrend", "ETH EMA21/55", "ETH EMA50/200", "ETH Donchian", "ETH Supertrend"];
  const baseDD = [65.2, 34.4, 53.6, 63.4, 82.8, 47.4, 44.9, 81.6];
  const sentDD = [52.2, 27.6, 35.6, 59.2, 47.1, 41.8, 39.0, 41.6];
  card(s, M, 1.5, 7.4, 4.25);
  s.addChart(pres.charts.BAR, [
    { name: "Trading Bot today (every alert)", labels, values: baseDD },
    { name: "With Sentinel (walk-forward)", labels, values: sentDD },
  ], { x: M + 0.1, y: 1.55, w: 7.2, h: 4.15, barDir: "col", barGrouping: "clustered", barGapWidthPct: 60,
       chartColors: [HEX.red, HEX.green], showTitle: true, title: "Max drawdown, % (lower is better)", titleColor: HEX.text, titleFontSize: 12, titleFontFace: "+mn-lt",
       showValue: true, dataLabelPosition: "outEnd", dataLabelColor: HEX.text, dataLabelFontSize: 8, dataLabelFormatCode: "0",
       showLegend: true, legendPos: "b", legendColor: HEX.text, legendFontSize: 9.5, legendFontFace: "+mn-lt",
       catAxisLabelColor: HEX.muted, catAxisLabelFontSize: 8.5, catAxisLabelFontFace: "+mn-lt",
       valAxisLabelColor: HEX.muted, valAxisLabelFontSize: 9, valAxisLabelFontFace: "+mn-lt", valAxisMaxVal: 100,
       valGridLine: { color: HEX.line, size: 0.5 }, catGridLine: { style: "none" }, objectName: "dd-chart" });
  txt(s, "4 common TradingView strategies × BTCUSD/ETHUSD 1h perps on Delta India, Jan-2025 → Nov-2026 after warm-up, 0.07%/side cost. Strictly walk-forward: each decision uses only trades closed before the alert. Honest caveat: against a random-skip control with the same skip-rate, Sentinel was clearly better on 3/4 ETH strategies (83rd–99th pct) but only at par on BTC. Round 2 adds funding, OI, IV and order-book features to close that gap.",
      { x: M, y: 5.85, w: 7.4, h: 1.05, fontSize: 9.5, color: S.muted, italic: true });

  // KPI callouts
  const kx = 8.15, kw = W - M - kx;
  const kpis = [["8 / 8", "strategies with a lower max drawdown", S.green], ["−16 pp", "average drawdown cut (≈25% relative)", S.green], ["7 / 8", "finished with a better total return", S.cyan]];
  kpis.forEach(([v, l, c], k) => {
    const x = kx + k * (kw / 3);
    txt(s, v, { x, y: 1.45, w: kw / 3 - 0.1, h: 0.6, fontSize: 28, bold: true, color: c });
    txt(s, l, { x, y: 2.05, w: kw / 3 - 0.15, h: 0.5, fontSize: 10, color: S.muted });
  });
  card(s, kx, 2.7, kw, 1.95);
  txt(s, "MEASURABLE BENEFITS WE WILL TRACK", { x: kx + 0.2, y: 2.82, w: kw - 0.4, h: 0.22, fontSize: 9.5, bold: true, color: S.cyan, charSpacing: 1 });
  txt(s, bullets([
    [{ text: "Risk: ", bold: true }, { text: "max drawdown, liquidations avoided, loss avoided vs profit forgone (net value of each block)." }],
    [{ text: "Speed: ", bold: true }, { text: "trades-to-detect strategy decay, vs the trader noticing at month-end." }],
    [{ text: "Quality: ", bold: true }, { text: "false-block rate, guard latency (p99 under 100 ms), share of trades with receipts." }],
    [{ text: "Strategy creation: ", bold: true }, { text: "overfit backtests flagged before go-live." }],
  ], 10.5, S.text, 2), { x: kx + 0.2, y: 3.08, w: kw - 0.35, h: 1.55 });
  card(s, kx, 4.8, kw, 2.1, S.panel2);
  txt(s, "ADOPTION PATH FOR TRADING BOT + ALGO BUILDER", { x: kx + 0.2, y: 4.92, w: kw - 0.4, h: 0.22, fontSize: 9.5, bold: true, color: S.amber, charSpacing: 1 });
  txt(s, bullets([
    [{ text: "1  Free health-check ", bold: true }, { text: "on every Algo Builder backtest pulls traders into the builder." }],
    [{ text: "2  Shadow mode by default ", bold: true }, { text: "on every Trading Bot webhook. Trust comes before delegation." }],
    [{ text: "3  'In-contract' badges ", bold: true }, { text: "for Algo Marketplace strategies make subscribers safer and stay longer." }],
    [{ text: "Adoption KPIs: ", bold: true }, { text: "bot activation, 30/90-day bot retention, paper-to-live conversion, % of live bots with a contract." }],
  ], 10.5, S.text, 2), { x: kx + 0.2, y: 5.18, w: kw - 0.35, h: 1.7 });
  s.addNotes("Slide 6. PoC results on Delta data: max drawdown fell on 8 of 8 strategy/asset combos, by 16 pp on average, and total return improved on 7 of 8. Caveat: versus a random-skip control, clearly better on ETH, at par on BTC; Round 2 adds richer features. KPIs for risk, speed, quality and adoption. Adoption path: free health check, default shadow mode, marketplace badges.");

  await pres.writeFile({ fileName: OUT });
  await applyTheme(OUT, THEME);
  console.log("wrote", OUT);
})().catch((e) => { console.error(e); process.exit(1); });
