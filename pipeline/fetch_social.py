"""Stage 2: fetch_social.

Input:  resolved config
Output: data/raw/social_lihkg.json
        data/raw/social_aastocks.json

Two independent social sources for one exchange. That is what "two different
sources per exchange" asks for, and it is deliberately capped at two so the
whole thing is achievable in evenings.

Post record:
  source, post_id, ticker, title, body, created_at, url, reactions, replies

sample mode: copies data/sample/social_<source>.json (no network).
live mode:   LIHKG through an Apify actor, AAStocks through a direct HTTP fetch.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from . import utils
from .utils import PipelineError, log

SOURCES = ("lihkg", "aastocks")


def _sample_path(source: str):
    return utils.DATA_SAMPLE / f"social_{source}.json"


def _out_path(source: str):
    return utils.DATA_RAW / f"social_{source}.json"


def tag_ticker(text: str, tickers: list[dict]) -> str | None:
    """Return the ticker whose keywords appear most often, or None."""
    lowered = text.lower()
    best, best_hits = None, 0
    for t in tickers:
        hits = 0
        for kw in t["keywords"]:
            if not kw:
                continue
            needle = kw.lower()
            # Chinese keywords match as substrings; short numeric codes need a
            # word boundary or "700" would match inside any long number.
            if needle.isdigit() or needle.isascii():
                import re

                hits += len(re.findall(rf"(?<![0-9a-z]){re.escape(needle)}(?![0-9a-z])", lowered))
            else:
                hits += lowered.count(needle)
        if hits > best_hits:
            best, best_hits = t["ticker"], hits
    return best


def _normalise(raw: dict, source: str, tickers: list[dict]) -> dict | None:
    title = (raw.get("title") or "").strip()
    body = (raw.get("body") or "").strip()
    if not title and not body:
        return None
    ticker = raw.get("ticker") or tag_ticker(f"{title} {body}", tickers)
    if not ticker:
        return None
    return {
        "source": source,
        "post_id": str(raw.get("post_id") or ""),
        "ticker": ticker,
        "title": title,
        "body": body,
        "created_at": raw.get("created_at") or "",
        "url": raw.get("url") or "",
        "reactions": int(raw.get("reactions") or 0),
        "replies": int(raw.get("replies") or 0),
    }


# --------------------------------------------------------------------------
# live fetchers
# --------------------------------------------------------------------------
def _live_lihkg(cfg: dict, tickers: list[dict]) -> list[dict]:
    """Scrape LIHKG through an Apify actor."""
    token = utils.require_env("APIFY_TOKEN", "LIHKG scraping through Apify")
    actor = utils.require_env(
        "APIFY_LIHKG_ACTOR", "choosing which Apify actor scrapes LIHKG"
    )
    try:
        from apify_client import ApifyClient
    except ImportError as exc:
        raise PipelineError(
            "apify-client is not installed. It is only needed in live mode.\n"
            "  Fix: pip install -r requirements-live.txt"
        ) from exc

    social_cfg = cfg.get("sources", {})
    run_input = {"maxItems": 200}
    run_input.update(social_cfg.get("apify_input") or {})

    log(f"    apify actor   : {actor}")
    client = ApifyClient(token)
    try:
        call = client.actor(actor).call(run_input=run_input)
    except Exception as exc:  # network, quota, bad actor id
        raise PipelineError(
            f"Apify call failed: {exc}\n"
            f"  Check: is APIFY_TOKEN valid, is the free-tier quota used up,\n"
            f"  and is APIFY_LIHKG_ACTOR the id of an actor that still exists?"
        ) from exc
    if not call:
        raise PipelineError("Apify returned no run. Check the actor id in .env.")

    dataset_id = getattr(call, "default_dataset_id", None)
    items = list(client.dataset(dataset_id).iterate_items()) if dataset_id else []
    log(f"    apify items   : {len(items)}")

    posts, skipped = [], 0
    for item in items:
        raw = {
            "title": item.get("title") or item.get("subject") or "",
            "body": (
                item.get("message")
                or item.get("content")
                or item.get("body")
                or item.get("text")
                or ""
            ),
            "created_at": (
                item.get("createdAt")
                or item.get("created_at")
                or item.get("time")
                or item.get("date")
                or ""
            ),
            "url": item.get("url") or item.get("link") or "",
            "post_id": item.get("postId") or item.get("id") or "",
            "reactions": item.get("likes") or item.get("likeCount") or 0,
            "replies": item.get("replyCount") or item.get("comments") or 0,
        }
        post = _normalise(raw, "lihkg", tickers)
        if post is None:
            skipped += 1
        else:
            posts.append(post)
    if skipped:
        log(f"    unmapped/off-topic items skipped: {skipped}")
    return posts


def _live_aastocks(cfg: dict, tickers: list[dict]) -> list[dict]:
    """Fetch the AAStocks discussion pages directly.

    Best effort: AAStocks changes markup and blocks plain clients, so selectors
    come from configs/hk.json and are easy to adjust. If this returns nothing
    the stage falls back to the bundled sample for this source and says so.
    """
    import re

    import requests
    from bs4 import BeautifulSoup

    acfg = cfg.get("sources", {}).get("aastocks", {})
    template = acfg.get("url_template", "")
    if not template:
        raise PipelineError("configs/hk.json has no sources.aastocks.url_template.")

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
        ),
        "Accept-Language": "zh-HK,zh;q=0.9,en;q=0.8",
    }
    posts = []
    for page in range(1, int(acfg.get("max_pages", 1)) + 1):
        url = template.format(page=page)
        try:
            resp = requests.get(url, headers=headers, timeout=20)
            resp.raise_for_status()
        except Exception as exc:
            log(f"    aastocks page {page} failed: {exc}")
            continue
        soup = BeautifulSoup(resp.text, "html.parser")
        nodes = soup.select(acfg.get("item_selector", ""))
        log(f"    aastocks page {page}: {len(nodes)} candidate nodes")
        for node in nodes:
            title_el = node.select_one(acfg.get("title_selector", "a"))
            body_el = node.select_one(acfg.get("body_selector", "div"))
            if title_el is None:
                continue
            title = title_el.get_text(" ", strip=True)
            body = body_el.get_text(" ", strip=True) if body_el else ""
            link = title_el.get("href", "")
            post = _normalise(
                {
                    "title": title,
                    "body": body,
                    "url": link if link.startswith("http") else f"http://www.aastocks.com{link}",
                    "post_id": re.sub(r"\W+", "-", link)[-40:],
                    "created_at": "",
                },
                "aastocks",
                tickers,
            )
            if post:
                posts.append(post)
    return posts


# --------------------------------------------------------------------------
# stage entry point
# --------------------------------------------------------------------------
def run(cfg: dict) -> dict:
    tickers = cfg["tickers"]
    summary = {}

    for source in cfg.get("sources", {}).get("social", list(SOURCES)):
        if source not in SOURCES:
            log(f"  ! unknown social source {source!r}, skipped")
            continue

        if cfg["live"]:
            log(f"  {source}: live")
            if source == "lihkg":
                posts = _live_lihkg(cfg, tickers)
            else:
                posts = _live_aastocks(cfg, tickers)
            if not posts:
                log(f"  ! {source} returned 0 posts in live mode.")
                log(f"    Falling back to the bundled sample for {source} so the")
                log(f"    pipeline still completes. Fix the fetcher before you")
                log(f"    quote any number from this run.")
                posts = [
                    p
                    for p in utils.load_json(_sample_path(source))
                ]
        else:
            log(f"  {source}: bundled sample")
            raw = utils.load_json(_sample_path(source))
            posts = [p for p in (_normalise(r, source, tickers) for r in raw) if p]

        utils.save_json(_out_path(source), posts)
        per_ticker: dict[str, int] = {}
        for p in posts:
            per_ticker[p["ticker"]] = per_ticker.get(p["ticker"], 0) + 1
        dates = sorted({p["created_at"][:10] for p in posts if p["created_at"]})
        summary[source] = {
            "posts": len(posts),
            "per_ticker": per_ticker,
            "first_date": dates[0] if dates else "",
            "last_date": dates[-1] if dates else "",
            "output": utils.rel(_out_path(source)),
        }
        log(f"    posts        : {len(posts)}  -> {utils.rel(_out_path(source))}")
        if dates:
            log(f"    date range   : {dates[0]} to {dates[-1]}")

    return {"sources": summary}
