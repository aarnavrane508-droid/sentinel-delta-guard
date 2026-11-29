"""
Sentinel proof-of-concept: a pre-trade guard + live drift monitor sitting between a
TradingView-style webhook strategy and execution on Delta Exchange.

Strict walk-forward: every decision at time t uses only data and trade outcomes known before t.
"""
import json, sys
import numpy as np, pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier

FEE = 0.0005 + 0.0002          # taker fee + slippage, per side
P_BLOCK, P_HALF = 0.40, 0.50   # fixed a-priori thresholds (not tuned on test)
MIN_TRAIN, RETRAIN = 80, 20

def load(sym):
    df = pd.read_csv(f"data/{sym}_1h.csv", index_col=0, parse_dates=True)
    return df[df.volume > 0].copy()

def features(df):
    c = df.close; r = np.log(c).diff()
    tr = pd.concat([df.high - df.low, (df.high - c.shift()).abs(), (df.low - c.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(24).mean()
    f = pd.DataFrame(index=df.index)
    f["vol24"] = r.rolling(24).std()
    f["vol168"] = r.rolling(168).std()
    f["vol_ratio"] = f.vol24 / f.vol168
    f["vol_pct"] = f.vol168.rolling(24*90, min_periods=24*30).rank(pct=True)
    f["eff48"] = (c - c.shift(48)).abs() / (c.diff().abs().rolling(48).sum())   # trend efficiency
    f["eff168"] = (c - c.shift(168)).abs() / (c.diff().abs().rolling(168).sum())
    f["dist200"] = (c - c.ewm(span=200).mean()) / atr
    f["ret24"] = c.pct_change(24); f["ret168"] = c.pct_change(168)
    f["volu_z"] = (np.log1p(df.volume) - np.log1p(df.volume).rolling(168).mean()) / np.log1p(df.volume).rolling(168).std()
    f["range_comp"] = (df.high.rolling(24).max() - df.low.rolling(24).min()) / (df.high.rolling(168).max() - df.low.rolling(168).min())
    f["hour"] = df.index.hour
    return f

def base_strategy(df, fast=21, slow=55):
    """Typical retail TradingView strategy: EMA crossover, stop-and-reverse. Signal on bar close, fill next open."""
    ef, es = df.close.ewm(span=fast).mean(), df.close.ewm(span=slow).mean()
    pos = np.sign(ef - es)
    sig = pos.diff().fillna(0) != 0
    idx = np.where(sig.values)[0]
    trades = []
    for a, b in zip(idx[:-1], idx[1:]):
        if a + 1 >= len(df) or b + 1 >= len(df): break
        d = pos.iloc[a]
        entry, exit_ = df.open.iloc[a + 1], df.open.iloc[b + 1]
        gross = d * (exit_ / entry - 1)
        trades.append(dict(signal_time=df.index[a], entry_time=df.index[a + 1], exit_time=df.index[b + 1],
                           side=int(d), ret=gross - 2 * FEE, bars=b - a))
    return pd.DataFrame(trades)

def max_dd(eq):
    return float((eq / eq.cummax() - 1).min())

def stats(rets, label, years):
    eq = (1 + rets).cumprod()
    tr = rets[rets != 0]
    return dict(label=label, total_return=float(eq.iloc[-1] - 1), cagr=float(eq.iloc[-1] ** (1 / years) - 1),
                max_drawdown=max_dd(eq), trades_taken=int((rets != 0).sum()),
                win_rate=float((tr > 0).mean()) if len(tr) else 0.0,
                avg_trade=float(tr.mean()) if len(tr) else 0.0,
                sharpe_per_trade=float(tr.mean() / tr.std() * np.sqrt(len(tr) / years)) if len(tr) > 2 else 0.0)

def run(sym):
    df = load(sym); f = features(df); t = base_strategy(df)
    X = f.loc[t.signal_time].reset_index(drop=True)
    X["side"] = t.side.values
    # recent live performance of the strategy itself (known before signal: only trades already exited)
    t["y"] = (t.ret > 0).astype(int)
    p = np.full(len(t), np.nan); model = None; last_fit = -10**9
    recent = []
    for i in range(len(t)):
        known = t.index[t.exit_time <= t.signal_time[i]]
        k = len(known)
        r5 = t.ret.iloc[known[-5:]].mean() if k >= 5 else 0.0
        recent.append(r5)
    X["recent5"] = recent
    for i in range(len(t)):
        known = t.index[t.exit_time <= t.signal_time[i]]
        if len(known) < MIN_TRAIN: continue
        if model is None or len(known) - last_fit >= RETRAIN:
            model = HistGradientBoostingClassifier(max_depth=3, max_iter=150, learning_rate=0.05,
                                                   min_samples_leaf=15, l2_regularization=1.0, random_state=0)
            model.fit(X.iloc[known], t.y.iloc[known]); last_fit = len(known)
        p[i] = model.predict_proba(X.iloc[[i]])[0, 1]
    t["p_win"] = p
    live = t[~np.isnan(p)].copy()
    # Pre-trade guard: allow / half-size / block
    live["size_guard"] = np.where(live.p_win < P_BLOCK, 0.0, np.where(live.p_win < P_HALF, 0.5, 1.0))
    # Drift monitor: one-sided CUSUM on shortfall vs. the strategy's own in-sample "health contract"
    contract = t.iloc[:MIN_TRAIN]
    mu0, sd0 = contract.ret.mean(), contract.ret.std()
    k_ref, h = 0.25 * sd0, 4 * sd0
    s, mode, sizes, modes, shadow = 0.0, 1.0, [], [], []
    for r, g in zip(live.ret, live.size_guard):
        sizes.append(g * mode); modes.append(mode)
        s = max(0.0, s + (mu0 - r) - k_ref)            # accumulate underperformance (realised, incl. shadow trades)
        if s > h: mode = 0.0 if mode == 0.5 else 0.5; s = h / 2  # de-risk ladder: 100% -> 50% -> paper
        elif s == 0.0 and mode < 1.0: mode = min(1.0, mode + 0.5)  # recover when performance returns to contract
    live["drift_mode"] = modes
    live["size_sentinel"] = np.array(sizes)
    years = (live.exit_time.iloc[-1] - live.entry_time.iloc[0]).days / 365.25
    out = dict(symbol=sym, period=[str(live.entry_time.iloc[0].date()), str(live.exit_time.iloc[-1].date())],
               n_signals=len(live), years=round(years, 2),
               baseline=stats(live.ret, "Trading Bot today (every alert executed)", years),
               guard_only=stats(live.ret * live.size_guard, "Pre-trade Guard only", years),
               sentinel=stats(live.ret * live.size_sentinel, "Sentinel (Guard + Drift monitor)", years))
    blocked = live[live.size_guard == 0]
    out["blocked"] = dict(n=len(blocked), share=len(blocked) / len(live),
                          losers_in_blocked=float((blocked.ret <= 0).mean()) if len(blocked) else 0,
                          losers_in_baseline=float((live.ret <= 0).mean()),
                          loss_avoided=float(-blocked.ret[blocked.ret < 0].sum()),
                          profit_forgone=float(blocked.ret[blocked.ret > 0].sum()))
    # regime "edge map" from the contract period + everything known: vol tercile x trend tercile
    allx = X.assign(ret=t.ret.values).dropna()
    allx["vol_regime"] = pd.qcut(allx.vol_pct, 3, labels=["Low vol", "Mid vol", "High vol"])
    allx["trend_regime"] = pd.qcut(allx.eff168, 3, labels=["Choppy", "Mixed", "Trending"])
    edge = allx.pivot_table(index="vol_regime", columns="trend_regime", values="ret", aggfunc="mean", observed=False)
    out["edge_map_bps"] = (edge * 1e4).round(1).to_dict()
    live.to_csv(f"out/{sym}_trades.csv")
    return out, live

if __name__ == "__main__":
    import os; os.makedirs("out", exist_ok=True)
    res = {}
    for sym in sys.argv[1:] or ["BTCUSD", "ETHUSD"]:
        o, _ = run(sym); res[sym] = o
    json.dump(res, open("out/results.json", "w"), indent=2, default=str)
    print(json.dumps(res, indent=2, default=str))
