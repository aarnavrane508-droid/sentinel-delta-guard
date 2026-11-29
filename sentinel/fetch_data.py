"""Download historical OHLCV candles from Delta Exchange India's public Trade Data API."""
import json, time, urllib.request, sys
import pandas as pd

BASE = "https://api.india.delta.exchange/v2/history/candles"

def fetch(symbol="BTCUSD", resolution="1h", days=900, step_hours=1900):
    end = int(time.time()); start = end - days * 86400
    rows, t = [], start
    while t < end:
        t2 = min(t + step_hours * 3600, end)
        url = f"{BASE}?resolution={resolution}&symbol={symbol}&start={t}&end={t2}"
        with urllib.request.urlopen(url, timeout=30) as r:
            rows += json.load(r)["result"]
        t = t2
    df = pd.DataFrame(rows).drop_duplicates("time").sort_values("time")
    df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
    return df.set_index("time")

if __name__ == "__main__":
    sym = sys.argv[1] if len(sys.argv) > 1 else "BTCUSD"
    df = fetch(sym)
    df.to_csv(f"data/{sym}_1h.csv")
    print(sym, len(df), df.index.min(), df.index.max())
