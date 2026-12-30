"""Stage 4: fetch_prices.

Input: resolved config
Output: data/raw/prices.csv                (columns: date,ticker,open,high,low,close,volume)
        data/processed/price_failures.json (which tickers got no data, where the
                                            rest came from, and why anything failed)

sample mode: copies data/sample/prices.csv, a real HKEX snapshot taken on
 2026-12-29 for the five tickers in configs/hk.json.

live mode: Yahoo Finance's chart API, with Eastmoney's K-line feed as a fallback.
Neither needs an API key, and neither uses a cookie.

Why not yfinance any more
-------------------------
yfinance first fetches a cookie and a crumb from Yahoo before it will return
prices. On some networks that handshake times out. yfinance then carries on
without the crumb, gets an empty result for every ticker, and reports it as
"possibly delisted; no price data found", which is neither a delisting nor a
symbol problem. That message cost real time on 2026-12-30.

The chart endpoint below returns the same daily bars from the same source with
one plain GET and no cookie:

  https://query1.finance.yahoo.com/v8/finance/chart/0700.HK?period1=..&period2=..&interval=1d

Being polite, because Yahoo throttles by IP
-------------------------------------------
One request per symbol per source, a short pause between symbols, and a single
retry only on a network error (never on HTTP 429, where retrying makes it
worse). If Yahoo answers 429 for two symbols in a row, the rest of the run goes
straight to the fallback instead of knocking again.

The fallback: Eastmoney
-----------------------
https://push2his.eastmoney.com/api/qt/stock/kline/get returns HKEX daily bars
as plain JSON with no key. Checked against Yahoo on 2026-07-06 and 2026-07-07:
same open, high, low, close and volume, to the cent and the share. Unadjusted,
which matches Yahoo's raw close.

Every ticker that comes back empty is recorded in price_failures.json, printed
at the end of this stage, and named in the report. Nothing is dropped silently.
"""
from __future__ import annotations

import calendar
import json
import time
from datetime import datetime, timedelta

from . import utils
from .utils import PipelineError, log

OUTPUT = utils.DATA_RAW / "prices.csv"
FAILURES = utils.DATA_PROCESSED / "price_failures.json"
COLUMNS = ["date", "ticker", "open", "high", "low", "close", "volume"]

YAHOO_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
EASTMONEY_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
EASTMONEY_HK_MARKET = "116"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "application/json,text/plain,*/*",
}
ATTEMPTS = 2          # one request, plus one retry on a network error only
RETRY_PAUSE = 2.0     # seconds before that retry
PAUSE_BETWEEN_SYMBOLS = 0.8
TIMEOUT = 20
YAHOO_STRIKES_BEFORE_GIVING_UP = 2
EPOCH = datetime(1970, 1, 1)


class PriceFetchError(RuntimeError):
    """One symbol could not be fetched from one source. Reason is fit for the log."""


def _window(cfg: dict) -> tuple[datetime, datetime]:
    end = datetime.now() + timedelta(days=1)
    start = end - timedelta(days=int(cfg.get("price_history_days", 180)))
    return start, end


def _get(session, url: str, params: dict) -> dict:
    """GET one URL with one polite retry on a network error. Returns parsed JSON."""
    reason = "no attempt made"
    for attempt in range(1, ATTEMPTS + 1):
        try:
            resp = session.get(url, params=params, headers=HEADERS, timeout=TIMEOUT)
        except Exception as exc:  # timeouts, DNS, proxy, TLS
            reason = f"{type(exc).__name__}: {exc}"
            if attempt < ATTEMPTS:
                time.sleep(RETRY_PAUSE)
                continue
            raise PriceFetchError(reason) from exc
        if resp.status_code == 429:
            # Retrying a 429 only deepens the throttle.
            raise PriceFetchError("HTTP 429, rate limited")
        if resp.status_code >= 400:
            raise PriceFetchError(f"HTTP {resp.status_code}")
        try:
            return resp.json()
        except json.JSONDecodeError as exc:
            raise PriceFetchError(f"response was not JSON ({exc})") from exc
    raise PriceFetchError(reason)


# --------------------------------------------------------------------------- #
# Yahoo
# --------------------------------------------------------------------------- #
def _yahoo_rows(session, symbol: str, start: datetime, end: datetime) -> list[dict]:
    params = {
        "period1": calendar.timegm(datetime.combine(start.date(), datetime.min.time()).timetuple()),
        "period2": calendar.timegm(datetime.combine(end.date(), datetime.min.time()).timetuple()),
        "interval": "1d",
        "includePrePost": "false",
        "events": "div,splits",
    }
    payload = _get(session, YAHOO_URL.format(symbol=symbol), params)

    chart = (payload or {}).get("chart") or {}
    error = chart.get("error")
    if error:
        detail = error.get("description") or error.get("code") or str(error)
        raise PriceFetchError(f"Yahoo error: {detail}")
    results = chart.get("result") or []
    if not results:
        raise PriceFetchError("Yahoo returned no result")

    result = results[0]
    stamps = result.get("timestamp") or []
    quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    closes = quote.get("close") or []
    if not stamps or not closes:
        raise PriceFetchError("Yahoo returned no daily bars in this window")

    # Timestamps are market-open instants in UTC; shift by the exchange offset so
    # each bar keeps its exchange trading date.
    offset = int((result.get("meta") or {}).get("gmtoffset") or 0)

    def series(name: str) -> list:
        return quote.get(name) or []

    opens, highs, lows, volumes = series("open"), series("high"), series("low"), series("volume")

    def pick(values: list, i: int, fallback: float) -> float:
        value = values[i] if i < len(values) else None
        return float(value) if value is not None else fallback

    rows = []
    for i, stamp in enumerate(stamps):
        close = closes[i] if i < len(closes) else None
        if close is None:  # a halted or half-formed bar
            continue
        day = (EPOCH + timedelta(seconds=int(stamp) + offset)).date()
        volume = volumes[i] if i < len(volumes) else None
        rows.append(
            {
                "date": day.strftime("%Y-%m-%d"),
                "ticker": symbol,
                "open": round(pick(opens, i, float(close)), 3),
                "high": round(pick(highs, i, float(close)), 3),
                "low": round(pick(lows, i, float(close)), 3),
                "close": round(float(close), 3),
                "volume": int(volume) if volume else 0,
            }
        )
    if not rows:
        raise PriceFetchError("every bar in the window had an empty close")
    return rows


# --------------------------------------------------------------------------- #
# Eastmoney (fallback, Hong Kong only)
# --------------------------------------------------------------------------- #
def _eastmoney_secid(symbol: str) -> str:
    code, _, suffix = symbol.partition(".")
    if suffix.upper() != "HK" or not code.isdigit():
        raise PriceFetchError(f"no Eastmoney fallback for {symbol} (Hong Kong only)")
    return f"{EASTMONEY_HK_MARKET}.{code.zfill(5)}"


def _eastmoney_rows(session, symbol: str, start: datetime, end: datetime) -> list[dict]:
    params = {
        "secid": _eastmoney_secid(symbol),
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56",
        "klt": "101",  # daily
        "fqt": "0",  # unadjusted, same convention as Yahoo's raw close
        "beg": start.strftime("%Y%m%d"),
        "end": end.strftime("%Y%m%d"),
        "lmt": "1000",
    }
    payload = _get(session, EASTMONEY_URL, params)
    data = (payload or {}).get("data")
    if not data:
        raise PriceFetchError("Eastmoney returned no data for this symbol")
    klines = data.get("klines") or []
    if not klines:
        raise PriceFetchError("Eastmoney returned no daily bars in this window")

    rows = []
    for line in klines:
        parts = line.split(",")
        if len(parts) < 6:
            continue
        day, open_, close_, high_, low_, volume = parts[:6]
        try:
            rows.append(
                {
                    "date": day,
                    "ticker": symbol,
                    "open": round(float(open_), 3),
                    "high": round(float(high_), 3),
                    "low": round(float(low_), 3),
                    "close": round(float(close_), 3),
                    "volume": int(float(volume)),
                }
            )
        except ValueError:
            continue
    if not rows:
        raise PriceFetchError("Eastmoney bars could not be parsed")
    return rows


# --------------------------------------------------------------------------- #
# Per-symbol fetch with fallback
# --------------------------------------------------------------------------- #
def _fetch_symbol(session, symbol: str, start: datetime, end: datetime,
                  use_yahoo: bool) -> tuple[list[dict], str]:
    """Return (rows, source). Raises PriceFetchError with every reason tried."""
    problems: list[str] = []
    if use_yahoo:
        try:
            return _yahoo_rows(session, symbol, start, end), "yahoo"
        except PriceFetchError as exc:
            problems.append(f"yahoo: {exc}")
            if "429" in str(exc):
                problems.append("__yahoo_throttled__")
    else:
        problems.append("yahoo: skipped, it was rate limiting this network")
    try:
        return _eastmoney_rows(session, symbol, start, end), "eastmoney"
    except PriceFetchError as exc:
        problems.append(f"eastmoney: {exc}")
    throttled = "__yahoo_throttled__" in problems
    problems = [p for p in problems if p != "__yahoo_throttled__"]
    reason = "; ".join(problems)
    if throttled:
        reason += " (Yahoo was rate limiting this network)"
    raise PriceFetchError(reason)


def _live(cfg: dict) -> tuple[list[dict], list[dict], dict]:
    """Fetch every ticker. Returns (rows, failures, sources). Never drops one silently."""
    try:
        import requests
    except ImportError as exc:
        raise PipelineError(
            "requests is not installed.\n  Fix: pip install -r requirements.txt"
        ) from exc

    tickers = cfg["tickers"]
    start, end = _window(cfg)
    log(f" yahoo chart   : {len(tickers)} tickers, {start:%Y-%m-%d} to {end:%Y-%m-%d}")

    rows: list[dict] = []
    failures: list[dict] = []
    sources: dict[str, str] = {}
    yahoo_strikes = 0
    use_yahoo = True

    with requests.Session() as session:
        for index, item in enumerate(tickers):
            symbol = item["ticker"]
            name = item.get("name", symbol)
            try:
                got, source = _fetch_symbol(session, symbol, start, end, use_yahoo)
            except PriceFetchError as exc:
                reason = str(exc)
                failures.append({"ticker": symbol, "name": name, "reason": reason})
                log(f"   ! {symbol:<10} no prices: {reason}")
                if use_yahoo and ("429" in reason or "rate limiting" in reason):
                    yahoo_strikes += 1
            else:
                rows.extend(got)
                sources[symbol] = source
                log(f"     {symbol:<10} {len(got):>4} sessions {got[0]['date']} to "
                    f"{got[-1]['date']}  [{source}]")
                yahoo_strikes = 0 if source == "yahoo" else yahoo_strikes

            if use_yahoo and yahoo_strikes >= YAHOO_STRIKES_BEFORE_GIVING_UP:
                use_yahoo = False
                log("   ! Yahoo is rate limiting this network. Using the Eastmoney")
                log("     fallback for the rest of this run instead of retrying it.")

            if index < len(tickers) - 1:
                time.sleep(PAUSE_BETWEEN_SYMBOLS)
    return rows, failures, sources


def run(cfg: dict) -> dict:
    import pandas as pd

    if cfg["live"]:
        rows, failures, sources = _live(cfg)
        frame = pd.DataFrame(rows, columns=COLUMNS)
    else:
        log(" yahoo chart   : bundled snapshot (sample mode, no network)")
        frame = pd.read_csv(utils.DATA_SAMPLE / "prices.csv")
        failures = []
        sources = {}

    requested = [t["ticker"] for t in cfg["tickers"]]
    got = sorted(frame["ticker"].unique().tolist()) if len(frame) else []
    missing = [t for t in requested if t not in got]
    fallback = sorted(t for t, src in sources.items() if src != "yahoo")

    # The stage records its own gaps, whatever the mode, so a list left over from
    # an earlier run can never be mistaken for this one.
    utils.save_json(
        FAILURES,
        {
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "mode": cfg.get("mode", "sample"),
            "requested": requested,
            "with_prices": got,
            "failed": failures,
            "missing": missing,
            "sources": sources,
            "fallback_source": fallback,
        },
    )

    if frame.empty:
        raise PipelineError(
            "No ticker returned any price data, so there is nothing to report.\n"
            f"  Both sources failed for all {len(requested)} tickers. Reasons are in\n"
            f"  {utils.rel(FAILURES)}.\n"
            "  If the reasons are Timeout or ConnectionError, this network is blocking\n"
            "  outbound HTTPS to query1.finance.yahoo.com and push2his.eastmoney.com.\n"
            "  Fix: set HTTPS_PROXY in .env if you have a proxy, or run it on another\n"
            "  network (a phone hotspot is enough). Then run this stage again:\n"
            "  python run_all.py --stage fetch_prices"
        )

    frame = frame.sort_values(["ticker", "date"]).reset_index(drop=True)
    frame.to_csv(OUTPUT, index=False)

    per_ticker = frame.groupby("ticker")["date"].agg(["count", "min", "max"])
    for ticker, row in per_ticker.iterrows():
        log(f"     {ticker:<10} {int(row['count']):>4} sessions {row['min']} to {row['max']}")
    log(f"     rows         : {len(frame)} -> {utils.rel(OUTPUT)}")

    if fallback:
        log(f"     fallback     : {', '.join(fallback)} came from Eastmoney, not Yahoo")

    if missing:
        names = {t["ticker"]: t.get("name", t["ticker"]) for t in cfg["tickers"]}
        log(f"     missing      : {len(missing)} of {len(requested)} tickers have NO prices")
        for ticker in missing:
            reason = next((f["reason"] for f in failures if f["ticker"] == ticker), "unknown")
            log(f"       {ticker:<10} {names.get(ticker, '')} - {reason}")
        log(f"     recorded     : {utils.rel(FAILURES)}")
        log("     The report names these tickers instead of showing only the ones that")
        log("     worked. Re-run this stage to retry them.")
    else:
        log(f"     missing      : none, all {len(requested)} tickers have prices")

    return {
        "rows": int(len(frame)),
        "tickers": {t: int(n) for t, n in frame.groupby("ticker")["date"].count().items()},
        "missing": missing,
        "failed": failures,
        "sources": sources,
        "output": utils.rel(OUTPUT),
        "failures": utils.rel(FAILURES),
    }
