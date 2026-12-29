"""Stage 4: fetch_prices.

Input:  resolved config
Output: data/raw/prices.csv  (columns: date,ticker,open,high,low,close,volume)

sample mode: copies data/sample/prices.csv, a real HKEX snapshot taken on
             2026-12-29 for the five tickers in configs/hk.json.
live mode:   yfinance, no API key needed, free.
"""
from __future__ import annotations

import shutil
from datetime import datetime, timedelta

from . import utils
from .utils import PipelineError, log

OUTPUT = utils.DATA_RAW / "prices.csv"
COLUMNS = ["date", "ticker", "open", "high", "low", "close", "volume"]


def _live(cfg: dict) -> "object":
    import pandas as pd

    try:
        import yfinance as yf
    except ImportError as exc:
        raise PipelineError(
            "yfinance is not installed.\n  Fix: pip install -r requirements.txt"
        ) from exc

    tickers = [t["ticker"] for t in cfg["tickers"]]
    end = datetime.now() + timedelta(days=1)
    start = end - timedelta(days=int(cfg.get("price_history_days", 180)))
    log(f"    yfinance      : {len(tickers)} tickers, {start:%Y-%m-%d} to {end:%Y-%m-%d}")
    try:
        raw = yf.download(
            tickers,
            start=start.strftime("%Y-%m-%d"),
            end=end.strftime("%Y-%m-%d"),
            progress=False,
            auto_adjust=False,
            group_by="ticker",
            threads=False,
        )
    except Exception as exc:
        raise PipelineError(
            f"yfinance download failed: {exc}\n"
            f"  It needs outbound HTTPS. If you are behind a proxy set HTTPS_PROXY.\n"
            f"  If Yahoo is rate limiting you, wait a minute and re-run."
        ) from exc
    if raw is None or len(raw) == 0:
        raise PipelineError(
            "yfinance returned no rows. Check the ticker symbols in configs/hk.json\n"
            "  (Hong Kong tickers look like 0700.HK) and your network connection."
        )

    rows = []
    for ticker in tickers:
        try:
            sub = raw[ticker] if len(tickers) > 1 else raw
        except KeyError:
            log(f"    ! no price rows for {ticker}, skipped")
            continue
        sub = sub.dropna(subset=["Close"])
        for idx, row in sub.iterrows():
            rows.append(
                {
                    "date": idx.strftime("%Y-%m-%d"),
                    "ticker": ticker,
                    "open": round(float(row["Open"]), 3),
                    "high": round(float(row["High"]), 3),
                    "low": round(float(row["Low"]), 3),
                    "close": round(float(row["Close"]), 3),
                    "volume": int(row["Volume"]),
                }
            )
    return pd.DataFrame(rows, columns=COLUMNS)


def run(cfg: dict) -> dict:
    import pandas as pd

    if cfg["live"]:
        log("  yfinance: live")
        frame = _live(cfg)
    else:
        log("  yfinance: bundled snapshot")
        frame = pd.read_csv(utils.DATA_SAMPLE / "prices.csv")

    frame = frame.sort_values(["ticker", "date"]).reset_index(drop=True)
    frame.to_csv(OUTPUT, index=False)

    per_ticker = frame.groupby("ticker")["date"].agg(["count", "min", "max"])
    for ticker, row in per_ticker.iterrows():
        log(f"    {ticker:<10} {int(row['count']):>4} sessions  {row['min']} to {row['max']}")
    log(f"    rows         : {len(frame)}  -> {utils.rel(OUTPUT)}")
    return {
        "rows": int(len(frame)),
        "tickers": {t: int(n) for t, n in frame.groupby("ticker")["date"].count().items()},
        "output": utils.rel(OUTPUT),
    }
