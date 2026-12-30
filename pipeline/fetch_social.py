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

Live LIHKG notes (read this before changing the mapping)
--------------------------------------------------------
This was written against `claude_code_reviewer/lihkg-scraper-en`, whose search
mode takes exactly the keys configs/hk.json already sends (mode / keywords /
order / dateFrom / maxItems) and returns one row per thread with these fields:

    thread_id, title, content, own_text, quoted_text, quoted_author, author,
    category, reply_count, like_count, dislike_count, created_at,
    last_reply_at, thread_url, source_mode, source_query, scraped_at

Its full-thread mode returns reply rows instead (reply_id, thread_id, floor,
content, own_text, like_count, dislike_count, created_at, ...). Both shapes, and
the raw LIHKG api_v2 shape (thread.* with create_time / no_of_reply / post.msg),
are handled below.

Two consequences that matter for the numbers this stage produces:

1. Search mode returns listing-shaped rows: per the actor's own field table,
   content/own_text are null in listing mode and search results use the same
   row shape, so a post's text may be the thread title alone. That is still
   enough to score direction, and it is why the ticker is taken from the
   keyword that produced the row rather than only from the words in the title.
2. The actor's own description says full posts and replies have been unstable
   since 24 Dec 2026 and may return nothing. Search and listing are the stable
   modes. Do not build the report on thread mode without checking it first.

Nothing in this file claims the live path works. The mapping is written against
the actor's published dataset schema; the first live run is the test.
"""
from __future__ import annotations

import html
import json
import re
import time
from datetime import datetime, timedelta, timezone

from . import utils
from .utils import PipelineError, log

SOURCES = ("lihkg", "aastocks")

# Hong Kong has no daylight saving, so a fixed offset is correct here.
HKT = timezone(timedelta(hours=8))

# Full-width digits and letters turn up in forum posts ("７００"). Folding them
# to ASCII before keyword matching costs nothing and stops silent misses.
_FULLWIDTH = str.maketrans(
    "０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ"
    "ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ",
    "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
)


def _sample_path(source: str):
    return utils.DATA_SAMPLE / f"social_{source}.json"


def _out_path(source: str):
    return utils.DATA_RAW / f"social_{source}.json"


# --------------------------------------------------------------------------
# ticker tagging
# --------------------------------------------------------------------------
def _count_keyword(text: str, needle: str) -> int:
    """Count one keyword in already-lowered, width-folded text.

    Chinese keywords are matched as plain substrings, which is what forum
    Chinese needs: 騰訊股價 should match 騰訊.

    Numeric and Latin keywords need a boundary, or 700 would fire inside any
    longer number (a thread id like 1700007 would tag Tencent). The boundary is
    "not a digit or letter on either side". Numeric codes also accept leading
    zeros, because the same stock is written 700, 0700 and 00700.
    """
    if needle.isascii() and needle.isdigit():
        return len(re.findall(rf"(?<![0-9a-z])0*{re.escape(needle)}(?![0-9a-z])", text))
    if needle.isascii():
        return len(re.findall(rf"(?<![0-9a-z]){re.escape(needle)}(?![0-9a-z])", text))
    return text.count(needle)


def tag_ticker(text: str, tickers: list[dict]) -> str | None:
    """Return the ticker whose keywords appear most often, or None."""
    folded = (text or "").translate(_FULLWIDTH).lower()
    if not folded.strip():
        return None
    best, best_hits = None, 0
    for t in tickers:
        hits = 0
        for kw in t.get("keywords") or []:
            if not kw:
                continue
            hits += _count_keyword(folded, str(kw).translate(_FULLWIDTH).lower())
        if hits > best_hits:
            best, best_hits = t["ticker"], hits
    return best


# --------------------------------------------------------------------------
# tolerant field lookup
# --------------------------------------------------------------------------
# Every list below is ordered: the first key that exists with a usable value
# wins. They cover, in one place, the fields the three shapes we know about use.
_TITLE_KEYS = (
    "title", "subject", "thread_title", "threadTitle", "topic", "topic_title",
    "name", "headline",
)
_BODY_KEYS = (
    "own_text", "ownText", "content", "message", "msg", "body", "text",
    "originalText", "original_text", "post_text", "reply_text", "description",
    "snippet", "summary",
)
_TS_KEYS = (
    "created_at", "createdAt", "create_time", "createTime", "reply_time",
    "replyTime", "posted_at", "postedAt", "published_at", "publishedAt",
    "timestamp", "time", "date", "last_reply_at", "lastReplyAt",
    "last_reply_time",
)
_URL_KEYS = (
    "thread_url", "threadUrl", "url", "link", "sourceUrl", "source_url",
    "post_url", "permalink",
)
# post_id before thread_id: a reply row carries both and we want the post's own
# id, not the thread's.
_ID_KEYS = (
    "post_id", "postId", "reply_id", "replyId", "id", "thread_id", "threadId",
)
_LIKE_KEYS = (
    "like_count", "likeCount", "likes", "no_of_like", "num_likes", "upvotes",
    "score",
)
_DISLIKE_KEYS = ("dislike_count", "dislikeCount", "dislikes", "no_of_dislike")
_REPLY_KEYS = (
    "reply_count", "replyCount", "no_of_reply", "num_replies", "comment_count",
    "comments", "total_reply",
)
_WRAP_KEYS = ("thread", "post", "data", "item", "result", "payload", "topic", "record")
_REPLY_CONTAINERS = ("replies", "reply", "posts", "item_data", "comments", "items")

_TAG_RE = re.compile(r"<[^>]+>")
_UNUSABLE = (None, "", [], {})


def _pick(record: dict, keys: tuple) -> object:
    """First usable value for these keys, exact name first, then case-insensitive."""
    if not isinstance(record, dict):
        return None
    for k in keys:
        if k in record and record[k] not in _UNUSABLE:
            return record[k]
    # Tolerant second pass: "ReplyCount", "created-at", "reply count" all match.
    normalised = {
        re.sub(r"[^a-z0-9]", "", str(k).lower()): k
        for k in record
        if isinstance(k, str)
    }
    for k in keys:
        nk = re.sub(r"[^a-z0-9]", "", k.lower())
        actual = normalised.get(nk)
        if actual is not None and record.get(actual) not in _UNUSABLE:
            return record[actual]
    return None


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        return str(value)
    if not isinstance(value, str):
        return ""
    cleaned = _TAG_RE.sub(" ", value)
    cleaned = html.unescape(cleaned)
    cleaned = cleaned.replace("\u3000", " ")
    return re.sub(r"\s+", " ", cleaned).strip()


def _num(value, default: int = 0) -> int:
    """int() that survives '1,234', ' 84 ', '3 replies' and None."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        match = re.match(r"^\s*(-?\d[\d,]*)", value)
        if match:
            try:
                return int(match.group(1).replace(",", ""))
            except ValueError:
                return default
    return default


def _iso_hkt(value) -> str:
    """Normalise a timestamp to 'YYYY-MM-DDTHH:MM:SS+08:00', or ''.

    Handles epoch seconds, epoch milliseconds, ISO 8601 with or without a zone,
    and a few plain date formats. Anything unparseable becomes '' so the post is
    still kept and the align stage can report it, instead of the value crashing
    the stage or being silently invented.
    """
    if value in (None, ""):
        return ""
    if isinstance(value, (int, float)) or (
        isinstance(value, str) and re.fullmatch(r"\d{9,13}", value.strip())
    ):
        seconds = float(value)
        if seconds > 1e12:  # milliseconds
            seconds /= 1000.0
        if seconds < 1e9:  # not a plausible epoch
            return ""
        return datetime.fromtimestamp(seconds, tz=timezone.utc).astimezone(HKT).isoformat(
            timespec="seconds"
        )

    raw = str(value).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return f"{raw}T00:00:00+08:00"
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        parsed = None
        for fmt in (
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%Y/%m/%d %H:%M:%S",
            "%d/%m/%Y %H:%M",
            "%d/%m/%y",
            "%m/%d/%y",
        ):
            try:
                parsed = datetime.strptime(raw, fmt)
                break
            except ValueError:
                continue
        if parsed is None:
            return ""
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=HKT)
    return parsed.astimezone(HKT).isoformat(timespec="seconds")


def _unwrap(item: dict, depth: int = 0) -> dict:
    """Flatten one level of {"thread": {...}} / {"data": {...}} wrapping.

    Inner keys win; outer keys stay as a fallback so a wrapper that also carries
    its own title or url does not lose it.
    """
    if not isinstance(item, dict) or depth > 3:
        return item
    for key in _WRAP_KEYS:
        inner = item.get(key)
        if isinstance(inner, dict) and inner:
            merged = {k: v for k, v in item.items() if k != key}
            merged.update(inner)
            return _unwrap(merged, depth + 1)
    return item


def _reply_records(item: dict) -> list[dict]:
    """Pull reply/post dicts out of whatever container the actor used."""
    found: list[dict] = []
    for key in _REPLY_CONTAINERS:
        container = item.get(key)
        if isinstance(container, list):
            found.extend(x for x in container if isinstance(x, dict))
        elif isinstance(container, dict):
            for value in container.values():
                if isinstance(value, list):
                    found.extend(x for x in value if isinstance(x, dict))
                elif isinstance(value, dict):
                    found.append(value)
    return found


def _thread_url(thread_id: str, url: str) -> str:
    if url:
        return url
    if thread_id:
        return f"https://lihkg.com/thread/{thread_id}/page/1"
    return ""


def _posts_from_item(item: dict, ticker_hint: str | None, tickers: list[dict]) -> list[dict]:
    """Turn one Apify dataset item into zero or more post records.

    A dataset item is normally one thread row or one reply row. It can also be a
    raw api_v2 thread object carrying its posts, which is why this returns a
    list.
    """
    if not isinstance(item, dict):
        return []

    record = _unwrap(item)
    thread_id = _text(_pick(record, ("thread_id", "threadId"))) or _text(
        _pick(item, ("thread_id", "threadId"))
    )
    url = _thread_url(thread_id, _text(_pick(record, _URL_KEYS)))

    title = _text(_pick(record, _TITLE_KEYS))
    body = _text(_pick(record, _BODY_KEYS))
    post_id = _text(_pick(record, _ID_KEYS))

    records: list[dict] = []
    if title or body:
        records.append(
            {
                "title": title,
                "body": body,
                "created_at": _pick(record, _TS_KEYS),
                "url": url,
                "post_id": post_id,
                "reactions": _pick(record, _LIKE_KEYS),
                "replies": _pick(record, _REPLY_KEYS),
                "ticker": ticker_hint,
            }
        )

    for reply in _reply_records(record):
        reply_body = _text(_pick(reply, _BODY_KEYS))
        if not reply_body:
            continue
        records.append(
            {
                "title": "",
                "body": reply_body,
                "created_at": _pick(reply, _TS_KEYS),
                "url": url,
                "post_id": _text(_pick(reply, _ID_KEYS)),
                "reactions": _pick(reply, _LIKE_KEYS),
                "replies": _pick(reply, _REPLY_KEYS),
                "ticker": ticker_hint,
            }
        )
    return records


def _normalise(raw: dict, source: str, tickers: list[dict]) -> tuple[dict | None, str]:
    """Build the pipeline's post record, or explain why it cannot be built."""
    title = (raw.get("title") or "").strip()
    body = (raw.get("body") or "").strip()
    if not title and not body:
        return None, "no text"
    ticker = raw.get("ticker") or tag_ticker(f"{title} {body}", tickers)
    if not ticker:
        return None, "no ticker keyword in the text"
    return (
        {
            "source": source,
            "post_id": str(raw.get("post_id") or ""),
            "ticker": ticker,
            "title": title,
            "body": body,
            "created_at": _iso_hkt(raw.get("created_at")),
            "url": raw.get("url") or "",
            "reactions": _num(raw.get("reactions")),
            "replies": _num(raw.get("replies")),
        },
        "",
    )


def _map_items(
    items: list, source: str, tickers: list[dict], ticker_hint: str | None = None
) -> tuple[list[dict], dict]:
    """Map raw dataset items to posts, counting every reason a row was dropped."""
    posts: list[dict] = []
    reasons: dict[str, int] = {}
    seen: set[str] = set()
    undated = 0
    first_keys: list | None = None

    for item in items:
        if first_keys is None and isinstance(item, dict) and item:
            first_keys = [str(k) for k in item.keys()]
        records = _posts_from_item(item, ticker_hint, tickers)
        if not records:
            reasons["no usable title/body"] = reasons.get("no usable title/body", 0) + 1
        for raw in records:
            post, reason = _normalise(raw, source, tickers)
            if post is None:
                reasons[reason] = reasons.get(reason, 0) + 1
                continue
            key = post["post_id"] or f"{post['url']}|{post['title']}|{post['body']}"
            if key in seen:
                reasons["duplicate"] = reasons.get("duplicate", 0) + 1
                continue
            seen.add(key)
            if not post["created_at"]:
                undated += 1
            posts.append(post)

    info = {
        "raw_items": len(items),
        "dropped": reasons,
        "undated": undated,
        "first_keys": first_keys or [],
    }

    if first_keys is not None:
        log(f"    first item keys: {', '.join(first_keys)}")
    if reasons:
        detail = ", ".join(f"{n} {why}" for why, n in sorted(reasons.items()))
        log(f"    dropped rows   : {detail}")
    if undated:
        log(f"    posts with no usable date: {undated} (align will not use them)")
    if items and not posts:
        log("    ! every item was dropped. Raw keys of the first item are above.")
        log("      First item, truncated (this is what the mapping had to read):")
        try:
            preview = json.dumps(items[0], ensure_ascii=False)[:1500]
        except Exception:
            preview = repr(items[0])[:1500]
        log(f"      {preview}")
        log("      If the keys above are not in the candidate lists at the top of")
        log("      this file, add them there; nothing else needs to change.")
    return posts, info


# --------------------------------------------------------------------------
# live fetchers
# --------------------------------------------------------------------------
def _apify_client(token: str):
    try:
        from apify_client import ApifyClient
    except ImportError as exc:
        raise PipelineError(
            "apify-client is not installed. It is only needed in live mode.\n"
            "  Fix: pip install -r requirements-live.txt"
        ) from exc
    return ApifyClient(token)


def _run_field(run, *names):
    """Read a field off an Apify run, whether it comes back as a dict or object."""
    for name in names:
        if isinstance(run, dict):
            if run.get(name) not in _UNUSABLE:
                return run[name]
        else:
            value = getattr(run, name, None)
            if value not in _UNUSABLE:
                return value
    return None


def _call_actor(client, actor: str, run_input: dict, retries: int) -> tuple[list, dict]:
    """Run the actor and return (items, info). Retries an empty or failed run.

    This is the boundary where "the actor itself produced nothing" (rate limit,
    upstream change, bad actor id) is separated from "we produced items and
    could not read them". Both used to look identical in the run log.
    """
    info: dict = {"status": "", "status_message": "", "dataset_id": "", "attempts": 0}
    for attempt in range(retries + 1):
        info["attempts"] = attempt + 1
        try:
            run = client.actor(actor).call(run_input=run_input)
        except Exception as exc:
            info["status_message"] = f"{type(exc).__name__}: {exc}"
            log(f"      attempt {attempt + 1}: actor call raised: {info['status_message']}")
            if attempt < retries:
                time.sleep(min(30, 5 * (attempt + 1)))
            continue

        info["status"] = _run_field(run, "status") or ""
        info["status_message"] = _run_field(run, "status_message", "statusMessage") or ""
        dataset_id = _run_field(run, "default_dataset_id", "defaultDatasetId")
        info["dataset_id"] = str(dataset_id or "")
        items: list = []
        if dataset_id:
            try:
                items = [item for item in client.dataset(dataset_id).iterate_items()]
            except Exception as exc:
                info["status_message"] += f" | dataset read failed: {exc}"
                log(f"      attempt {attempt + 1}: dataset read failed: {exc}")
        info["items"] = len(items)
        if items or attempt >= retries:
            return items, info
        log(
            f"      attempt {attempt + 1}: run status {info['status']!r}, "
            f"0 dataset items; retrying"
        )
        time.sleep(min(30, 5 * (attempt + 1)))
    return [], info


def _search_keywords(ticker: dict, limit: int) -> list[str]:
    """Keywords to search LIHKG for one ticker.

    Chinese names first: LIHKG is a Cantonese board and searching it for
    "Tencent" finds English-language noise. One keyword per ticker is one actor
    run, so this stays at `limit` (default 1) unless the config raises it.
    """
    words = [str(k) for k in (ticker.get("keywords") or []) if k]
    chinese = [k for k in words if not k.isascii()]
    ordered = chinese + [k for k in words if k.isascii()]
    return ordered[: max(1, limit)]


def _live_lihkg(cfg: dict, tickers: list[dict]) -> tuple[list[dict], dict]:
    """Scrape LIHKG through an Apify actor.

    Search mode runs once per ticker so every row is attributed to the keyword
    that produced it. That removes the dependence on the thread title happening
    to contain a ticker name, which is the likeliest reason a search-mode run
    can return items and still end up with nothing usable: in search mode the
    body is usually null and LIHKG matches on more than the title.
    """
    token = utils.require_env("APIFY_TOKEN", "LIHKG scraping through Apify")
    actor = utils.require_env(
        "APIFY_LIHKG_ACTOR", "choosing which Apify actor scrapes LIHKG"
    )
    client = _apify_client(token)

    social_cfg = cfg.get("sources", {})
    base_input = dict(social_cfg.get("apify_input") or {})
    base_input.setdefault("maxItems", 200)
    # The actor turns on Apify's datacenter proxy by default; make it explicit,
    # because without a proxy LIHKG rate-limits the shared egress IPs (429) and
    # the run comes back empty rather than wrong.
    base_input.setdefault("proxyConfiguration", {"useApifyProxy": True})
    retries = int(social_cfg.get("apify_retries", 1))
    keyword_limit = int(social_cfg.get("apify_keywords_per_ticker", 1))
    mode = str(base_input.get("mode") or "").lower()
    # Search mode runs once per ticker by default, so a row's ticker comes from
    # the search that produced it. Set sources.apify_single_search_run to true
    # to send every keyword in one run instead: cheaper in run count, but then
    # a row is only tagged when its title or body names the stock.
    single_run = bool(social_cfg.get("apify_single_search_run", False))

    log(f"    apify actor   : {actor}")
    posts: list[dict] = []
    raw_items = 0
    runs = 0

    if mode == "search" and not single_run:
        for ticker in tickers:
            keywords = _search_keywords(ticker, keyword_limit)
            if not keywords:
                log(f"    {ticker['ticker']:<10} no search keyword, skipped")
                continue
            run_input = dict(base_input)
            run_input["keywords"] = keywords
            log(f"    {ticker['ticker']:<10} search {keywords}")
            items, info = _call_actor(client, actor, run_input, retries)
            runs += 1
            raw_items += len(items)
            log(
                f"      run {info['status'] or 'unknown'}, "
                f"{len(items)} items, attempt {info['attempts']}"
            )
            if info.get("status_message"):
                log(f"      run message: {info['status_message']}")
            mapped, _ = _map_items(items, "lihkg", tickers, ticker_hint=ticker["ticker"])
            posts.extend(mapped)
    else:
        log(f"    single run, mode {mode or 'default'}")
        items, info = _call_actor(client, actor, base_input, retries)
        runs += 1
        raw_items = len(items)
        log(
            f"      run {info['status'] or 'unknown'}, {len(items)} items, "
            f"attempt {info['attempts']}"
        )
        if info.get("status_message"):
            log(f"      run message: {info['status_message']}")
        posts, _ = _map_items(items, "lihkg", tickers)

    log(f"    apify runs    : {runs}, raw items: {raw_items}, kept: {len(posts)}")
    return posts, {"raw_items": raw_items, "runs": runs}


def _live_aastocks(cfg: dict, tickers: list[dict]) -> tuple[list[dict], dict]:
    """Fetch the AAStocks discussion pages directly.

    Best effort: AAStocks changes markup and blocks plain clients, so selectors
    come from configs/hk.json and are easy to adjust.
    """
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
    nodes_seen = 0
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
        nodes_seen += len(nodes)
        log(f"    aastocks page {page}: {len(nodes)} candidate nodes")
        for node in nodes:
            title_el = node.select_one(acfg.get("title_selector", "a"))
            body_el = node.select_one(acfg.get("body_selector", "div"))
            if title_el is None:
                continue
            title = title_el.get_text(" ", strip=True)
            body = body_el.get_text(" ", strip=True) if body_el else ""
            link = title_el.get("href", "")
            post, _ = _normalise(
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
    return posts, {"raw_items": nodes_seen}


# --------------------------------------------------------------------------
# stage entry point
# --------------------------------------------------------------------------
def run(cfg: dict) -> dict:
    tickers = cfg["tickers"]
    summary = {}
    social_cfg = cfg.get("sources", {})
    allow_fallback = bool(social_cfg.get("allow_sample_fallback", False))

    for source in social_cfg.get("social", list(SOURCES)):
        if source not in SOURCES:
            log(f"  ! unknown social source {source!r}, skipped")
            continue

        info: dict = {}
        fallback = False
        if cfg["live"]:
            log(f"  {source}: live")
            if source == "lihkg":
                posts, info = _live_lihkg(cfg, tickers)
            else:
                posts, info = _live_aastocks(cfg, tickers)
            if not posts:
                log(f"  ! {source} returned 0 usable posts in live mode.")
                if info.get("raw_items"):
                    log(
                        f"    The fetch produced {info['raw_items']} raw items and the"
                        " mapping dropped every one."
                    )
                    log("    That is a field-mapping or keyword problem, not a dead source.")
                else:
                    log("    The fetch itself produced no items at all (rate limit,")
                    log("    upstream change or a bad actor id), so there was nothing")
                    log("    to map.")
                if allow_fallback:
                    log("    sources.allow_sample_fallback is on: using the bundled")
                    log("    sample so the pipeline still completes. The report will")
                    log("    show sample numbers for this source.")
                    posts = [p for p in utils.load_json(_sample_path(source))]
                    fallback = True
                else:
                    log("    Writing an empty result for this source. No sample")
                    log("    stand-in, so the report cannot quote sample numbers as")
                    log("    if they were live.")
        else:
            log(f"  {source}: bundled sample")
            raw = utils.load_json(_sample_path(source))
            posts = [p for p, _ in (_normalise(r, source, tickers) for r in raw) if p]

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
            "raw_items": info.get("raw_items", 0),
            "fallback_to_sample": fallback,
        }
        log(f"    posts        : {len(posts)}  -> {utils.rel(_out_path(source))}")
        if dates:
            log(f"    date range   : {dates[0]} to {dates[-1]}")
        else:
            log("    date range   : none (no post carried a usable date)")

    return {"sources": summary}
