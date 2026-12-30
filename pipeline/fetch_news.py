"""Stage 3: fetch_news.

Input:  resolved config
Output: data/raw/news.json

sample mode: copies data/sample/news.json.
live mode:   Exa search, one query per ticker, results filtered to the window.

News record: source, ticker, title, url, published_at, snippet, domain
"""
from __future__ import annotations

from datetime import datetime, timedelta

from . import utils
from .utils import PipelineError, log
from .fetch_social import tag_ticker

OUTPUT = utils.DATA_RAW / "news.json"


def _sample() -> list[dict]:
    return utils.load_json(utils.DATA_SAMPLE / "news.json")


def _live(cfg: dict) -> list[dict]:
    key = utils.require_env("EXA_API_KEY", "news search through Exa")
    try:
        from exa_py import Exa
    except ImportError as exc:
        raise PipelineError(
            "exa-py is not installed. It is only needed in live mode.\n"
            "  Fix: pip install -r requirements-live.txt"
        ) from exc

    exa = Exa(key)
    days = int(cfg.get("lookback_days", 10))
    start = (datetime.now() - timedelta(days=days + 2)).strftime("%Y-%m-%d")

    items: list[dict] = []
    seen: set[str] = set()
    for t in cfg["tickers"]:
        query = f'{t["name"]} {t["ticker"].split(".")[0]} Hong Kong stock news'
        log(f"    exa query     : {query}")
        try:
            result = exa.search_and_contents(
                query,
                num_results=10,
                start_published_date=start,
                type="auto",
                text={"max_characters": 600},
            )
        except Exception as exc:
            raise PipelineError(
                f"Exa search failed: {exc}\n"
                f"  Check that EXA_API_KEY is valid and has credit left."
            ) from exc
        for r in getattr(result, "results", []) or []:
            url = getattr(r, "url", "") or ""
            if not url or url in seen:
                continue
            seen.add(url)
            items.append(
                {
                    "source": "exa",
                    "ticker": t["ticker"],
                    "title": getattr(r, "title", "") or "",
                    "url": url,
                    "published_at": getattr(r, "published_date", "") or "",
                    "snippet": (getattr(r, "text", "") or "")[:600],
                    "domain": getattr(r, "url", "").split("/")[2] if url.count("/") >= 2 else "",
                }
            )
    return items


def run(cfg: dict) -> dict:
    origin = "live"
    status = "live"
    if cfg["live"]:
        log("  exa: live")
        items = _live(cfg)
    else:
        log("  exa: bundled sample")
        origin, status = "sample", "sample"
        items = _sample()

    tickers = {t["ticker"] for t in cfg["tickers"]}
    cleaned = []
    for item in items:
        ticker = item.get("ticker")
        if ticker not in tickers:
            ticker = tag_ticker(f"{item.get('title','')} {item.get('snippet','')}", cfg["tickers"])
        if not ticker:
            continue
        item = dict(item)
        item["ticker"] = ticker
        item["origin"] = origin
        cleaned.append(item)

    utils.save_json(OUTPUT, cleaned)
    dates = sorted({i["published_at"][:10] for i in cleaned if i.get("published_at")})
    log(f"    items        : {len(cleaned)}  -> {utils.rel(OUTPUT)}")
    if dates:
        log(f"    date range   : {dates[0]} to {dates[-1]}")

    note = ""
    if not cleaned:
        status = "unavailable"
        note = "Exa returned no news items for these tickers"
        log(f"  ! exa: unavailable - {note}")
    utils.record_source_status(
        "exa",
        label="Exa",
        kind="news items",
        status=status,
        origin=origin,
        items=len(cleaned),
        note=note,
        first_date=dates[0] if dates else "",
        last_date=dates[-1] if dates else "",
        output=utils.rel(OUTPUT),
    )
    return {
        "items": len(cleaned),
        "first_date": dates[0] if dates else "",
        "last_date": dates[-1] if dates else "",
        "output": utils.rel(OUTPUT),
    }
