"""Stage 1: config.

Input:  a JSON file under configs/ (default configs/hk.json) plus .env
Output: data/processed/config_resolved.json

Resolves the config against the environment and checks it is usable before any
other stage spends time on network calls.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import utils
from .utils import PipelineError, log

OUTPUT = utils.DATA_PROCESSED / "config_resolved.json"

VALID_MODES = ("sample", "live")


def run(cfg: dict) -> dict:
    resolved = dict(cfg)

    mode = utils.env("CWT_MODE", "sample").lower() or "sample"
    if mode not in VALID_MODES:
        raise PipelineError(
            f"CWT_MODE={mode!r} is not valid. Use 'sample' or 'live'.\n"
            f"  Fix: open .env and set CWT_MODE=sample (or CWT_MODE=live)."
        )
    resolved["mode"] = mode
    resolved["live"] = mode == "live"

    # Environment overrides for the two tuning knobs.
    lookback = utils.env("CWT_LOOKBACK_DAYS")
    if lookback:
        resolved["lookback_days"] = int(lookback)
    history = utils.env("CWT_PRICE_HISTORY_DAYS")
    if history:
        resolved["price_history_days"] = int(history)

    if not resolved.get("tickers"):
        raise PipelineError("Config has no tickers. Add at least one to configs/hk.json.")

    resolved["tickers"] = [
        {
            "ticker": t["ticker"],
            "name": t.get("name", t["ticker"]),
            "keywords": t.get("keywords", []),
        }
        for t in resolved["tickers"]
    ]

    resolved["support_resistance"] = resolved.get(
        "support_resistance", {"method": "rolling_high_low", "window": 20}
    )
    resolved["prediction"] = resolved.get(
        "prediction",
        {"train_fraction": 0.7, "learning_rate": 0.35, "iterations": 4000, "l2": 0.01},
    )

    if resolved.get("implemented") is False:
        raise PipelineError(
            f"The {resolved.get('exchange')} config is shape-only in this kit.\n"
            f"  The fetchers here are written for Hong Kong (LIHKG + AAStocks).\n"
            f"  See README, 'Adding a second exchange', for what a second\n"
            f"  exchange needs: a social fetcher per source, a keyword list per\n"
            f"  ticker, and a sentiment lexicon in that language.\n"
            f"  The worked path is Hong Kong:  python run_all.py"
        )

    utils.save_json(OUTPUT, resolved)

    log(f"  exchange      : {resolved['exchange']} - {resolved.get('exchange_name', '')}")
    log(f"  mode          : {resolved['mode']}"
        + ("  (bundled sample data, no network)" if not resolved["live"]
           else "  (live fetching)"))
    log(f"  tickers       : {len(resolved['tickers'])}")
    for t in resolved["tickers"]:
        log(f"                  {t['ticker']:<10} {t['name']}")
    log(f"  social sources: {', '.join(resolved.get('sources', {}).get('social', []))}")
    log(f"  news sources  : {', '.join(resolved.get('sources', {}).get('news', []))}")
    log(f"  lookback      : {resolved['lookback_days']} trading days of posts")
    log(f"  price history : {resolved['price_history_days']} calendar days")
    sr = resolved["support_resistance"]
    log(f"  support/resist: {sr['method']}, window {sr['window']} sessions")
    log(f"  sentiment     : {resolved.get('sentiment', {}).get('backend', 'vader')}")
    if resolved["live"]:
        log("  keys          : "
            f"APIFY_TOKEN {utils.mask(utils.env('APIFY_TOKEN'))}, "
            f"EXA_API_KEY {utils.mask(utils.env('EXA_API_KEY'))}")
    return resolved
