"""Stage 6: align.

Input:  data/processed/scored_posts.json, data/raw/prices.csv
Output: data/processed/aligned_daily.csv

Puts text and price on the same row: one row per (ticker, trading session).

Mapping rule: a post is assigned to the most recent trading session at or
before its timestamp. A post written on Saturday belongs to Friday's session,
which is the session whose sentiment it could have reacted to.

Sentiment is aggregated two ways:
  mean_sentiment      plain average compound score of that day's texts
  sentiment_weighted  average weighted by (1 + log(1 + reactions + replies)),
                      so a post with 300 replies counts more than one with none

Columns written:
  date, ticker, mentions, news_mentions, mean_sentiment, sentiment_weighted,
  pos_count, neg_count, neu_count, pos_ratio, neg_ratio, close, ret_1d,
  next_close, next_ret, next_up, has_posts
"""
from __future__ import annotations

import math

from . import utils
from .utils import PipelineError, log

OUTPUT = utils.DATA_PROCESSED / "aligned_daily.csv"


def run(cfg: dict) -> dict:
    import pandas as pd

    scored = utils.load_json(utils.DATA_PROCESSED / "scored_posts.json")
    prices = pd.read_csv(utils.DATA_RAW / "prices.csv")
    prices["date"] = pd.to_datetime(prices["date"]).dt.date
    prices = prices.sort_values(["ticker", "date"]).reset_index(drop=True)

    items = scored["items"]
    if not items:
        raise PipelineError("scored_posts.json has no items. Run score_sentiment first.")

    # Trading calendar per ticker, taken from the price file.
    calendars = {
        ticker: sorted(group["date"].tolist())
        for ticker, group in prices.groupby("ticker")
    }

    import bisect

    def session_for(ticker: str, day) -> object | None:
        cal = calendars.get(ticker)
        if not cal:
            return None
        i = bisect.bisect_right(cal, day)
        return cal[i - 1] if i else None

    # ---- aggregate text per (ticker, session) ----------------------------
    buckets: dict[tuple, dict] = {}
    unmapped = 0
    for item in items:
        stamp = (item.get("created_at") or item.get("published_at") or "")[:10]
        if not stamp:
            unmapped += 1
            continue
        try:
            parsed = pd.to_datetime(stamp)
        except Exception:
            unmapped += 1
            continue
        # An empty or unreadable date parses to NaT, and NaT cannot be compared
        # with a date. Count it as unmapped instead of letting it crash the run.
        if pd.isna(parsed):
            unmapped += 1
            continue
        day = parsed.date()
        session = session_for(item["ticker"], day)
        if session is None:
            unmapped += 1
            continue
        key = (item["ticker"], session)
        b = buckets.setdefault(
            key,
            {"compounds": [], "weights": [], "labels": [], "social": 0, "news": 0},
        )
        sent = item["sentiment"]
        weight = 1.0 + math.log1p(item.get("reactions", 0) + item.get("replies", 0))
        b["compounds"].append(sent["compound"])
        b["weights"].append(weight)
        b["labels"].append(sent["label"])
        if item.get("kind") == "news":
            b["news"] += 1
        else:
            b["social"] += 1

    # ---- window: sessions spanned by the collected posts -----------------
    sessions = sorted({session for (_, session) in buckets})
    if not sessions:
        raise PipelineError(
            "No post could be mapped to a trading session. Check that post dates\n"
            "  overlap the price file."
        )
    first, last = sessions[0], sessions[-1]
    window = [d for d in sorted({d for cal in calendars.values() for d in cal})
              if first <= d <= last]
    log(f"  window        : {first} to {last}  ({len(window)} sessions)")
    if unmapped:
        log(f"  unmapped      : {unmapped} items had no usable date")

    rows = []
    for ticker in cfg["tickers"]:
        t = ticker["ticker"]
        frame = prices[prices["ticker"] == t].sort_values("date").reset_index(drop=True)
        if frame.empty:
            log(f"  ! no prices for {t}, skipped")
            continue
        frame["ret_1d"] = frame["close"].pct_change()
        frame["next_close"] = frame["close"].shift(-1)
        frame["next_ret"] = frame["next_close"] / frame["close"] - 1
        by_date = frame.set_index("date")

        for day in window:
            if day not in by_date.index:
                continue
            row = by_date.loc[day]
            b = buckets.get((t, day))
            if b:
                n = len(b["compounds"])
                comps = b["compounds"]
                weights = b["weights"]
                weighted = sum(c * w for c, w in zip(comps, weights)) / sum(weights)
                pos = b["labels"].count("positive")
                neg = b["labels"].count("negative")
                neu = b["labels"].count("neutral")
                rows.append(
                    {
                        "date": day,
                        "ticker": t,
                        "mentions": n,
                        "news_mentions": b["news"],
                        "mean_sentiment": round(sum(comps) / n, 4),
                        "sentiment_weighted": round(weighted, 4),
                        "pos_count": pos,
                        "neg_count": neg,
                        "neu_count": neu,
                        "pos_ratio": round(pos / n, 4),
                        "neg_ratio": round(neg / n, 4),
                        "close": float(row["close"]),
                        "ret_1d": float(row["ret_1d"]) if pd.notna(row["ret_1d"]) else 0.0,
                        "next_close": (
                            float(row["next_close"]) if pd.notna(row["next_close"]) else float("nan")
                        ),
                        "next_ret": (
                            float(row["next_ret"]) if pd.notna(row["next_ret"]) else float("nan")
                        ),
                        "next_up": (
                            int(row["next_ret"] > 0) if pd.notna(row["next_ret"]) else -1
                        ),
                        "has_posts": 1,
                    }
                )
            else:
                rows.append(
                    {
                        "date": day,
                        "ticker": t,
                        "mentions": 0,
                        "news_mentions": 0,
                        "mean_sentiment": 0.0,
                        "sentiment_weighted": 0.0,
                        "pos_count": 0,
                        "neg_count": 0,
                        "neu_count": 0,
                        "pos_ratio": 0.0,
                        "neg_ratio": 0.0,
                        "close": float(row["close"]),
                        "ret_1d": float(row["ret_1d"]) if pd.notna(row["ret_1d"]) else 0.0,
                        "next_close": (
                            float(row["next_close"]) if pd.notna(row["next_close"]) else float("nan")
                        ),
                        "next_ret": (
                            float(row["next_ret"]) if pd.notna(row["next_ret"]) else float("nan")
                        ),
                        "next_up": (
                            int(row["next_ret"] > 0) if pd.notna(row["next_ret"]) else -1
                        ),
                        "has_posts": 0,
                    }
                )

    out = pd.DataFrame(rows)
    if out.empty:
        raise PipelineError("Alignment produced no rows.")
    out.to_csv(OUTPUT, index=False)

    labelled = out[out["next_up"] >= 0]
    log(f"    rows         : {len(out)}  -> {utils.rel(OUTPUT)}")
    log(f"    labelled     : {len(labelled)} rows have a next-day outcome")
    log(f"    mentions     : {int(out['mentions'].sum())} in total, "
        f"{int((out['mentions'] > 0).sum())} ticker-days with chatter")
    return {
        "rows": int(len(out)),
        "labelled_rows": int(len(labelled)),
        "window_start": str(first),
        "window_end": str(last),
        "output": utils.rel(OUTPUT),
    }
