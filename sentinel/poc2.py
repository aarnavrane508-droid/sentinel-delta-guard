"""
Sentinel PoC v2 — Regime-aware pre-trade guard + live drift monitor, evaluated walk-forward
across several typical retail TradingView strategies on Delta Exchange BTCUSD / ETHUSD perpetuals.

Guard logic (explainable by construction):
  1. Classify the market at signal time into a regime cell: volatility tercile x trend-efficiency tercile.
     Tercile cut-offs are computed from PAST data only (expanding window).
  2. Estimate the strategy's expectancy in that cell from trades that had ALREADY CLOSED before the signal,
     shrunk towards the strategy's overall expectancy (empirical-Bayes / James-Stein style).
  3. Act:   posterior edge > 0           -> ALLOW (full size)
            -1 SE < posterior edge <= 0  -> RESIZE to 50%
            posterior edge <= -1 SE      -> BLOCK (trade is shadow-tracked in paper)
Drift monitor: CUSUM of realised (incl. shadow) trade returns vs. the strategy's own health contract;
   breach -> 50% size -> paper mode; auto-recovery when shadow performance returns to contract.
Control: the same number of trades skipped AT RANDOM (2000 Monte-Carlo draws) - proves the guard is
   choosing the right trades, not merely trading less.
"""
import json, os, sys
import numpy as np, pandas as pd

FEE = 0.0005 + 0.0002   # taker fee + slippage per side (conservative)
MIN_HIST, PRIOR_N = 40, 15
RNG = np.random.default_rng(7)

def load(sym):
    df = pd.read_csv(f"data/{sym}_1h.csv", index_col=0, parse_dates=True)
    return df[df.volume > 0].copy()

def regimes(df):
    c = df.close; r = np.log(c).diff()
    vol = r.rolling(168).std()
    eff = (c - c.shift(168)).abs() / c.diff().abs().rolling(168).sum()
    def past_tercile(s):
        q1 = s.expanding(24*30).quantile(1/3).shift(1); q2 = s.expanding(24*30).quantile(2/3).shift(1)
        return np.where(s <= q1, 0, np.where(s <= q2, 1, 2)), q1.notna()
    v, ok1 = past_tercile(vol); e, ok2 = past_tercile(eff)
    return pd.DataFrame({"vol_t": v, "trend_t": e, "ok": ok1 & ok2, "vol": vol, "eff": eff}, index=df.index)

# --- typical retail TradingView strategies (stop-and-reverse position series, signal on close) ---
def ema_cross(df, f, s):
    return np.sign(df.close.ewm(span=f).mean() - df.close.ewm(span=s).mean())
def donchian(df, n):
    hi, lo = df.high.rolling(n).max().shift(1), df.low.rolling(n).min().shift(1)
    p = pd.Series(np.where(df.close > hi, 1, np.where(df.close < lo, -1, np.nan)), index=df.index)
    return p.ffill().fillna(0)
def supertrend(df, n=10, m=3.0):
    tr = pd.concat([df.high-df.low,(df.high-df.close.shift()).abs(),(df.low-df.close.shift()).abs()],axis=1).max(axis=1)
    atr = tr.rolling(n).mean(); mid = (df.high+df.low)/2
    up, dn = (mid - m*atr).values, (mid + m*atr).values; c = df.close.values
    d = np.zeros(len(df)); fu, fd = up.copy(), dn.copy()
    for i in range(1, len(df)):
        if np.isnan(atr.iloc[i]): continue
        fu[i] = max(up[i], fu[i-1]) if c[i-1] > fu[i-1] else up[i]
        fd[i] = min(dn[i], fd[i-1]) if c[i-1] < fd[i-1] else dn[i]
        d[i] = 1 if c[i] > fd[i-1] else (-1 if c[i] < fu[i-1] else d[i-1])
    return pd.Series(d, index=df.index)

STRATS = {"EMA 21/55 cross": lambda d: ema_cross(d, 21, 55),
          "EMA 50/200 cross": lambda d: ema_cross(d, 50, 200),
          "Donchian 48h breakout": lambda d: donchian(d, 48),
          "Supertrend (10,3)": lambda d: supertrend(d)}

def to_trades(df, pos):
    pos = pos.values; ch = np.where(np.diff(pos) != 0)[0] + 1
    ch = [i for i in ch if pos[i] != 0]
    out = []
    for a, b in zip(ch[:-1], ch[1:]):
        if b + 1 >= len(df): break
        en, ex = df.open.iloc[a+1], df.open.iloc[b+1]
        out.append(dict(signal_time=df.index[a], entry_time=df.index[a+1], exit_time=df.index[b+1],
                        side=int(pos[a]), ret=pos[a]*(ex/en-1) - 2*FEE))
    return pd.DataFrame(out)

def max_dd(r):
    eq = np.cumprod(1 + np.asarray(r)); return float((eq/np.maximum.accumulate(eq) - 1).min())

def guard(t, reg):
    rg = reg.loc[t.signal_time]
    t = t.assign(cell=(rg.vol_t.values*3 + rg.trend_t.values), ok=rg.ok.values)
    size, edge, se_l, why = [], [], [], []
    for i in range(len(t)):
        known = t[(t.exit_time <= t.signal_time.iloc[i]) & t.ok]
        if len(known) < MIN_HIST or not t.ok.iloc[i]:
            size.append(1.0); edge.append(np.nan); se_l.append(np.nan); why.append("warm-up"); continue
        g_mu, g_sd = known.ret.mean(), known.ret.std()
        cell = known[known.cell == t.cell.iloc[i]].ret
        n = len(cell)
        post = (n*cell.mean() + PRIOR_N*g_mu)/(n + PRIOR_N) if n else g_mu
        se = g_sd/np.sqrt(n + PRIOR_N)
        edge.append(post); se_l.append(se)
        if post > 0: size.append(1.0); why.append("allow")
        elif post > -se: size.append(0.5); why.append("resize")
        else: size.append(0.0); why.append("block")
    return t.assign(edge=edge, se=se_l, size_guard=size, action=why)

def drift(t, contract_n=MIN_HIST):
    c = t.ret.iloc[:contract_n]; mu0, sd0 = c.mean(), c.std()
    k, h = 0.25*sd0, 4*sd0; s, mode, modes = 0.0, 1.0, []
    for r in t.ret:
        modes.append(mode)
        s = max(0.0, s + (mu0 - r) - k)
        if s > h: mode = 0.0 if mode <= 0.5 else 0.5; s = h/2
        elif s == 0.0 and mode < 1.0: mode = min(1.0, mode + 0.5)
    return np.array(modes)

def evaluate(sym, name, df, reg):
    t = guard(to_trades(df, STRATS[name](df)), reg)
    t["drift_mode"] = drift(t); t["size_sentinel"] = t.size_guard * t.drift_mode
    ev = t[t.action != "warm-up"].copy()
    base, g, s = ev.ret.values, (ev.ret*ev.size_guard).values, (ev.ret*ev.size_sentinel).values
    # random-skip control with identical size schedule shuffled across trades
    sizes = ev.size_guard.values
    rand = np.array([[np.prod(1+base*RNG.permutation(sizes))-1, max_dd(base*RNG.permutation(sizes))] for _ in range(2000)])
    tot = lambda r: float(np.prod(1+r)-1)
    blk = ev[ev.size_guard == 0]
    return dict(symbol=sym, strategy=name, n_trades=len(ev),
                start=str(ev.entry_time.iloc[0].date()), end=str(ev.exit_time.iloc[-1].date()),
                base_ret=tot(base), base_dd=max_dd(base), base_win=float((base > 0).mean()),
                guard_ret=tot(g), guard_dd=max_dd(g),
                sent_ret=tot(s), sent_dd=max_dd(s),
                rand_ret_median=float(np.median(rand[:,0])), rand_dd_median=float(np.median(rand[:,1])),
                guard_ret_pctile_vs_random=float((rand[:,0] < tot(g)).mean()),
                guard_dd_pctile_vs_random=float((rand[:,1] < max_dd(g)).mean()),
                blocked=int((ev.size_guard == 0).sum()), resized=int((ev.size_guard == 0.5).sum()),
                avg_ret_blocked=float(blk.ret.mean()) if len(blk) else None,
                avg_ret_allowed=float(ev[ev.size_guard == 1].ret.mean()),
                loss_avoided=float(-blk.ret[blk.ret < 0].sum()), profit_forgone=float(blk.ret[blk.ret > 0].sum())), t

if __name__ == "__main__":
    os.makedirs("out", exist_ok=True); rows = []
    for sym in ["BTCUSD", "ETHUSD"]:
        df = load(sym); reg = regimes(df)
        for name in STRATS:
            r, t = evaluate(sym, name, df, reg); rows.append(r)
            t.to_csv(f"out/{sym}_{name.split()[0]}_{name.split()[1].replace('/','-')}_trades.csv")
    res = pd.DataFrame(rows); res.to_csv("out/results_v2.csv", index=False)
    pd.set_option("display.width", 250); pd.set_option("display.max_columns", 30)
    print(res[["symbol","strategy","n_trades","base_ret","base_dd","guard_ret","guard_dd","sent_ret","sent_dd",
               "rand_ret_median","rand_dd_median","guard_ret_pctile_vs_random","guard_dd_pctile_vs_random",
               "blocked","resized","avg_ret_blocked","avg_ret_allowed"]].round(3).to_string())
