"""Stage 7: extract_signals.

Input:  data/processed/aligned_daily.csv, data/raw/prices.csv
Output: data/processed/signals.json

One record per ticker, which is the unit the brief asks for:
  ticker, asset name, current price, sentiment, direction, position,
  support and resistance.

Support and resistance
----------------------
Method: rolling high/low over the last N sessions (N = 20, from configs/hk.json).
  support    = lowest low of those 20 sessions
  resistance = highest high of those 20 sessions
This is the simplest honest version. It is not a forecast: it says where price
has repeatedly stopped falling and stopped rising recently. It breaks when
price makes a new high or new low, because then the level sits at the edge of
the window by definition. The report and README both say so.
"""
from __future__ import annotations

from datetime import datetime, timezone

from . import utils
from .utils import PipelineError, log

OUTPUT = utils.DATA_PROCESSED / "signals.json"
BULL = 0.15
BEAR = -0.15


def _direction(score: float) -> str:
    if score >= BULL:
        return "bullish"
    if score <= BEAR:
        return "bearish"
    return "neutral"


def _position_label(pct: float) -> str:
    if pct <= 20:
        return "near support"
    if pct <= 40:
        return "lower half"
    if pct <= 60:
        return "mid range"
    if pct <= 80:
        return "upper half"
    return "near resistance"


def run(cfg: dict) -> dict:
    import pandas as pd

    aligned = pd.read_csv(utils.DATA_PROCESSED / "aligned_daily.csv")
    aligned["date"] = pd.to_datetime(aligned["date"]).dt.date
    prices = pd.read_csv(utils.DATA_RAW / "prices.csv")
    prices["date"] = pd.to_datetime(prices["date"]).dt.date
    prices = prices.sort_values(["ticker", "date"])

    sr_cfg = cfg.get("support_resistance", {})
    window = int(sr_cfg.get("window", 20))
    method = sr_cfg.get("method", "rolling_high_low")
    if method != "rolling_high_low":
        raise PipelineError(
            f"support_resistance.method={method!r} is not implemented.\n"
            f"  Only 'rolling_high_low' exists in this kit. Set it in configs/hk.json."
        )

    names = {t["ticker"]: t["name"] for t in cfg["tickers"]}
    signals = []

    for ticker in cfg["tickers"]:
        t = ticker["ticker"]
        frame = prices[prices["ticker"] == t].reset_index(drop=True)
        if frame.empty:
            continue
        last = frame.iloc[-1]
        recent = frame.tail(window)

        support = float(recent["low"].min())
        resistance = float(recent["high"].max())
        price = float(last["close"])
        span = resistance - support
        position_pct = ((price - support) / span * 100.0) if span > 0 else 50.0
        position_pct = max(0.0, min(100.0, position_pct))

        rows = aligned[aligned["ticker"] == t].sort_values("date")
        recent_rows = rows.tail(5)
        last3 = rows.tail(3)

        def weighted_mean(frame_slice) -> float:
            w = frame_slice["mentions"].astype(float) + 1.0
            vals = frame_slice["sentiment_weighted"].astype(float)
            if w.sum() == 0:
                return 0.0
            return float((vals * w).sum() / w.sum())

        sentiment_3d = weighted_mean(last3) if len(last3) else 0.0
        sentiment_5d = weighted_mean(recent_rows) if len(recent_rows) else 0.0

        earlier = rows.tail(6).head(3)
        prior = weighted_mean(earlier) if len(earlier) else 0.0
        delta = sentiment_3d - prior
        if delta > 0.05:
            trend = "improving"
        elif delta < -0.05:
            trend = "fading"
        else:
            trend = "flat"

        mentions = int(rows["mentions"].sum())
        news_mentions = int(rows["news_mentions"].sum())
        direction = _direction(sentiment_3d)
        position_label = _position_label(position_pct)

        prev_close = float(frame.iloc[-2]["close"]) if len(frame) > 1 else price
        change_pct = (price / prev_close - 1) * 100 if prev_close else 0.0

        signals.append(
            {
                "ticker": t,
                "asset_name": names.get(t, t),
                "current_price": round(price, 3),
                "currency": cfg.get("currency", "HKD"),
                "as_of": str(last["date"]),
                "price_change_1d_pct": round(change_pct, 2),
                "mentions": mentions,
                "news_mentions": news_mentions,
                "sentiment_3d": round(sentiment_3d, 4),
                "sentiment_5d": round(sentiment_5d, 4),
                "sentiment_trend": trend,
                "direction": direction,
                "position_pct": round(position_pct, 1),
                "position_label": position_label,
                "support": round(support, 3),
                "resistance": round(resistance, 3),
                "distance_to_support_pct": round((price / support - 1) * 100, 2) if support else 0.0,
                "distance_to_resistance_pct": (
                    round((resistance / price - 1) * 100, 2) if price else 0.0
                ),
                "support_resistance_method": f"rolling low/high, last {window} sessions",
                "support_resistance_window": window,
                "recent_closes": [
                    [str(r.date), float(r.close)] for r in frame.tail(30).itertuples()
                ],
                "ticker_days_with_posts": int((rows["mentions"] > 0).sum()),
                "ticker_days_total": int(len(rows)),
            }
        )

    if not signals:
        raise PipelineError("No signals produced. Check that prices and alignment exist.")

    signals.sort(key=lambda s: (-s["mentions"], -s["sentiment_3d"]))
    for rank, signal in enumerate(signals, start=1):
        signal["mention_rank"] = rank

    payload = {
        "meta": {
            "exchange": cfg.get("exchange"),
            "exchange_name": cfg.get("exchange_name"),
            "currency": cfg.get("currency", "HKD"),
            "mode": cfg["mode"],
            "as_of": max(s["as_of"] for s in signals),
            "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "support_resistance_method": "rolling low/high",
            "support_resistance_window": window,
            "sentiment_direction_bands": {"bullish": f">= {BULL}", "bearish": f"<= {BEAR}"},
            "sort": "mentions desc, then 3-day sentiment desc",
        },
        "signals": signals,
    }
    utils.save_json(OUTPUT, payload)

    log(f"    tickers      : {len(signals)}  -> {utils.rel(OUTPUT)}")
    for s in signals:
        log(
            f"    #{s['mention_rank']} {s['ticker']:<10} {s['asset_name'][:22]:<22} "
            f"{s['current_price']:>8.2f}  sent {s['sentiment_3d']:+.3f} "
            f"{s['direction']:<8} {s['position_label']:<16} "
            f"S {s['support']:.2f} / R {s['resistance']:.2f}  "
            f"({s['mentions']} mentions)"
        )
    return {"signals": len(signals), "output": utils.rel(OUTPUT)}
