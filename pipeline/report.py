"""Stage 8: report.

Input:  data/processed/signals.json, data/processed/scored_posts.json,
        data/processed/aligned_daily.csv, reports/prediction.json (optional)
Output: reports/report.html

One self-contained HTML file. No CDN, no web fonts, no external images, so it
opens correctly with no internet connection. Rows are sorted by mention count,
then by sentiment score, which is the order the brief asks for.
"""
from __future__ import annotations

import html

from . import utils
from .utils import PipelineError, log

OUTPUT = utils.REPORTS / "report.html"

COLOURS = {
    "bullish": ("#0f7b3f", "#e6f4ea"),
    "bearish": ("#b42318", "#fdecea"),
    "neutral": ("#5b6470", "#eef0f3"),
}


def esc(value) -> str:
    return html.escape(str(value), quote=True)


def sparkline(closes: list[list], width: int = 430, height: int = 64) -> str:
    if len(closes) < 2:
        return '<span class="muted">no price series</span>'
    values = [c[1] for c in closes]
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1.0
    pad = 4
    step = (width - pad * 2) / (len(values) - 1)
    points = []
    for i, v in enumerate(values):
        x = pad + i * step
        y = height - pad - ((v - lo) / span) * (height - pad * 2)
        points.append(f"{x:.1f},{y:.1f}")
    stroke = "#0f7b3f" if values[-1] >= values[0] else "#b42318"
    return (
        f'<svg class="spark" viewBox="0 0 {width} {height}" width="{width}" '
        f'height="{height}" role="img" aria-label="last {len(values)} closes">'
        f'<polyline fill="none" stroke="{stroke}" stroke-width="2" '
        f'stroke-linejoin="round" stroke-linecap="round" points="{" ".join(points)}"/>'
        "</svg>"
    )


def sentiment_gauge(score: float) -> str:
    pct = (max(-1.0, min(1.0, score)) + 1) / 2 * 100
    return (
        '<div class="gauge" title="sentiment score">'
        '<div class="gauge-track"></div>'
        '<div class="gauge-mid"></div>'
        f'<div class="gauge-dot" style="left:{pct:.1f}%"></div>'
        "</div>"
    )


def position_bar(pct: float, support: float, resistance: float) -> str:
    pct = max(0.0, min(100.0, pct))
    return (
        '<div class="pos">'
        f'<span class="pos-edge">{support:,.2f}</span>'
        '<div class="pos-track">'
        '<div class="pos-zone"></div>'
        f'<div class="pos-dot" style="left:{pct:.1f}%"></div>'
        "</div>"
        f'<span class="pos-edge">{resistance:,.2f}</span>'
        "</div>"
    )


def direction_pill(direction: str) -> str:
    fg, bg = COLOURS.get(direction, COLOURS["neutral"])
    return f'<span class="pill" style="color:{fg};background:{bg}">{esc(direction)}</span>'


CSS = """
:root {
  --ink:#15191e; --muted:#6b7280; --line:#e3e6ea; --bg:#f6f7f9; --card:#ffffff;
  --accent:#1f3a5f;
}
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--ink);
  font:15px/1.55 -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif; }
.wrap { max-width:1120px; margin:0 auto; padding:32px 24px 64px; }
header { border-bottom:2px solid var(--accent); padding-bottom:18px; margin-bottom:22px; }
h1 { font-size:26px; margin:0 0 6px; letter-spacing:-0.2px; }
h2 { font-size:17px; margin:34px 0 12px; }
.sub { color:var(--muted); font-size:14px; }
.badges { margin-top:12px; display:flex; gap:8px; flex-wrap:wrap; }
.badge { font-size:12px; padding:4px 10px; border-radius:999px; border:1px solid var(--line);
  background:#fff; color:var(--muted); }
.badge.live { border-color:#0f7b3f; color:#0f7b3f; background:#e6f4ea; }
.badge.sample { border-color:#a15c00; color:#a15c00; background:#fff4e0; }
.notice { border-left:4px solid #a15c00; background:#fff8ec; padding:12px 16px;
  border-radius:4px; margin:18px 0; font-size:14px; }
.cards { display:grid; grid-template-columns:repeat(auto-fit, minmax(200px, 1fr)); gap:14px; }
.card { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:16px; }
.card .tk { font-size:12px; color:var(--muted); letter-spacing:0.4px; }
.card .nm { font-weight:600; margin:2px 0 10px; font-size:15px; }
.card .px { font-size:22px; font-weight:600; letter-spacing:-0.3px; }
.card .chg { font-size:13px; margin-left:6px; }
.card .meta { margin-top:10px; font-size:13px; color:var(--muted); display:flex;
  justify-content:space-between; gap:8px; }
table { width:100%; border-collapse:collapse; background:var(--card);
  border:1px solid var(--line); border-radius:10px; overflow:hidden; font-size:14px; }
th { text-align:left; font-size:12px; text-transform:uppercase; letter-spacing:0.5px;
  color:var(--muted); background:#fafbfc; padding:11px 12px; border-bottom:1px solid var(--line);
  font-weight:600; }
td { padding:12px; border-bottom:1px solid var(--line); vertical-align:middle; }
tr:last-child td { border-bottom:none; }
td.num, th.num { text-align:right; font-variant-numeric:tabular-nums; }
.gauge { position:relative; width:104px; height:16px; margin-bottom:2px; }
.gauge-track { position:absolute; inset:0; top:6px; height:4px; border-radius:2px;
  background:linear-gradient(90deg,#b42318,#e3e6ea 50%,#0f7b3f); opacity:0.85; }
.gauge-mid { position:absolute; left:50%; top:2px; height:12px; width:1px; background:#c6cbd2; }
.gauge-dot { position:absolute; top:2px; width:12px; height:12px; border-radius:50%;
  background:#fff; border:2px solid var(--accent); transform:translateX(-50%); }
.pos { display:flex; align-items:center; gap:6px; min-width:190px; margin-bottom:2px; }
.pos-track { position:relative; flex:1; height:6px; border-radius:3px; background:#e3e6ea; }
.pos-zone { position:absolute; inset:0; border-radius:3px;
  background:linear-gradient(90deg,#dbe7f6,#f6e7c8); }
.pos-dot { position:absolute; top:-4px; width:14px; height:14px; border-radius:50%;
  background:#fff; border:2px solid var(--accent); transform:translateX(-50%); }
.pos-edge { font-size:11px; color:var(--muted); font-variant-numeric:tabular-nums; }
.pill { font-size:12px; padding:3px 9px; border-radius:999px; font-weight:600;
  text-transform:capitalize; }
.up { color:#0f7b3f; } .down { color:#b42318; }
.muted { color:var(--muted); }
.detail { background:var(--card); border:1px solid var(--line); border-radius:10px;
  padding:16px 18px; margin-bottom:12px; }
.detail-head { display:flex; justify-content:space-between; align-items:baseline; gap:12px;
  flex-wrap:wrap; margin-bottom:10px; }
.detail-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr));
  gap:12px; margin-top:14px; }
.kv { font-size:13px; }
.kv .k { color:var(--muted); font-size:12px; }
.kv .v { font-variant-numeric:tabular-nums; font-weight:600; }
.spark { display:block; }
.notes { font-size:14px; }
.notes li { margin-bottom:8px; }
code { background:#eef0f3; padding:1px 5px; border-radius:4px; font-size:13px; }
footer { margin-top:40px; padding-top:16px; border-top:1px solid var(--line);
  color:var(--muted); font-size:12px; }
"""


def build(signals_payload: dict, sentiment_meta: dict, align_meta: dict,
          prediction: dict | None, provenance: list[dict], cfg: dict) -> str:
    meta = signals_payload["meta"]
    signals = signals_payload["signals"]
    sample_mode = meta.get("mode") == "sample"

    mode_badge = (
        '<span class="badge sample">SAMPLE DATA, not live</span>'
        if sample_mode
        else '<span class="badge live">LIVE DATA</span>'
    )

    cards = []
    for s in signals:
        chg = s["price_change_1d_pct"]
        chg_cls = "up" if chg >= 0 else "down"
        cards.append(
            '<div class="card">'
            f'<div class="tk">{esc(s["ticker"])}</div>'
            f'<div class="nm">{esc(s["asset_name"])}</div>'
            f'<div><span class="px">{s["current_price"]:,.2f}</span>'
            f'<span class="chg {chg_cls}">{chg:+.2f}%</span>'
            f'<span class="muted" style="font-size:12px"> {esc(s["currency"])}</span></div>'
            f'<div class="meta"><span>{s["mentions"]} mentions</span>'
            f'<span>{esc(s["sentiment_trend"])}</span></div>'
            "</div>"
        )

    rows = []
    for s in signals:
        rows.append(
            "<tr>"
            f'<td class="num">{s["mention_rank"]}</td>'
            f'<td><strong>{esc(s["ticker"])}</strong><br>'
            f'<span class="muted" style="font-size:12px">{esc(s["asset_name"])}</span></td>'
            f'<td class="num">{s["current_price"]:,.2f}</td>'
            f'<td>{sentiment_gauge(s["sentiment_3d"])}'
            f'<span class="muted" style="font-size:12px">{s["sentiment_3d"]:+.3f}</span></td>'
            f'<td>{direction_pill(s["direction"])}</td>'
            f'<td>{position_bar(s["position_pct"], s["support"], s["resistance"])}'
            f'<span class="muted" style="font-size:12px">{esc(s["position_label"])} '
            f'({s["position_pct"]:.0f}% of range)</span></td>'
            f'<td class="num">{s["mentions"]}</td>'
            f'<td class="num">{s["support"]:,.2f}</td>'
            f'<td class="num">{s["resistance"]:,.2f}</td>'
            "</tr>"
        )

    details = []
    for s in signals:
        details.append(
            '<div class="detail">'
            f'<div class="detail-head"><div><strong>{esc(s["ticker"])}</strong> '
            f'<span class="muted">{esc(s["asset_name"])}</span></div>'
            f"<div>{direction_pill(s['direction'])}</div></div>"
            f"{sparkline(s['recent_closes'])}"
            '<div class="detail-grid">'
            f'<div class="kv"><div class="k">price</div><div class="v">'
            f'{s["current_price"]:,.2f} {esc(s["currency"])}</div></div>'
            f'<div class="kv"><div class="k">3-day sentiment</div><div class="v">'
            f'{s["sentiment_3d"]:+.3f}</div></div>'
            f'<div class="kv"><div class="k">5-day sentiment</div><div class="v">'
            f'{s["sentiment_5d"]:+.3f}</div></div>'
            f'<div class="kv"><div class="k">mentions (social / news)</div><div class="v">'
            f'{s["mentions"] - s["news_mentions"]} / {s["news_mentions"]}</div></div>'
            f'<div class="kv"><div class="k">support</div><div class="v">'
            f'{s["support"]:,.2f}</div></div>'
            f'<div class="kv"><div class="k">resistance</div><div class="v">'
            f'{s["resistance"]:,.2f}</div></div>'
            f'<div class="kv"><div class="k">to support</div><div class="v">'
            f'{s["distance_to_support_pct"]:+.2f}%</div></div>'
            f'<div class="kv"><div class="k">to resistance</div><div class="v">'
            f'{s["distance_to_resistance_pct"]:+.2f}%</div></div>'
            "</div></div>"
        )

    if prediction:
        res = prediction["results"]
        pred_html = (
            f'<p>Logistic regression on {len(prediction["features"])} sentiment features, '
            f'time-based split: {prediction["split"]["train_rows"]} train rows, '
            f'{prediction["split"]["test_rows"]} test rows, no shuffle.</p>'
            '<table style="max-width:560px">'
            '<tr><th>Model</th><th class="num">Accuracy</th></tr>'
            "<tr><td>Logistic regression (test set)</td>"
            f'<td class="num">{res["model_accuracy"]*100:.1f}%</td></tr>'
            f'<tr><td>Naive baseline ({esc(res["naive_baseline_rule"])})</td>'
            f'<td class="num">{res["naive_baseline_accuracy"]*100:.1f}%</td></tr></table>'
            f'<p class="notes" style="margin-top:12px"><strong>Verdict:</strong> '
            f'{esc(prediction["verdict"])}.</p>'
        )
        if prediction.get("warnings"):
            pred_html += '<ul class="notes">' + "".join(
                f"<li>{esc(w)}</li>" for w in prediction["warnings"]
            ) + "</ul>"
    else:
        pred_html = '<p class="muted">Prediction stage has not been run.</p>'

    notice = ""
    if sample_mode:
        notice = (
            '<div class="notice"><strong>This report was built from bundled sample data.</strong> '
            "The prices are a real HKEX snapshot, but the forum posts and news items are "
            "synthetic, and their sentiment was generated independently of the price moves. "
            "Use this run to check that the pipeline works end to end. Do not submit numbers "
            "from it as findings. Set <code>CWT_MODE=live</code> in <code>.env</code> and "
            "re-run to produce the version you report on.</div>"
        )

    # The price stage records what it could not fetch, and where the rest came from.
    # Tickers with no prices are absent from every table below, so the report has to
    # say so rather than quietly showing only the ones that worked.
    failed_prices: list[dict] = []
    fallback_prices: list[str] = []
    failures_path = utils.DATA_PROCESSED / "price_failures.json"
    if failures_path.exists():
        try:
            price_meta = utils.load_json(failures_path)
        except Exception:
            price_meta = {}
        failed_prices = price_meta.get("failed") or []
        fallback_prices = price_meta.get("fallback_source") or []

    ticker_badge = f"{len(signals)} tickers"
    price_notice = ""
    if failed_prices:
        ticker_badge = f"{len(signals)} of {len(failed_prices) + len(signals)} tickers"
        listed = ", ".join(
            f'{esc(f.get("name") or f["ticker"])} ({esc(f["ticker"])})' for f in failed_prices
        )
        reasons = "".join(
            f'<li><code>{esc(f["ticker"])}</code>: {esc(f.get("reason", "no reason recorded"))}</li>'
            for f in failed_prices
        )
        price_notice = (
            '<div class="notice"><strong>No price data for '
            f'{len(failed_prices)} of {len(failed_prices) + len(signals)} tickers.</strong> '
            f'{listed} returned no daily prices, so they are missing from every table '
            "in this report. That is a failed price fetch on this run, not a delisting "
            "and not a view that these stocks cannot be traded. Reasons reported by the "
            f"price stage:<ul class=\"notes\" style=\"margin:8px 0 0\">{reasons}</ul>"
            "Re-run to retry them: <code>python run_all.py --stages "
            "fetch_prices,align,extract_signals,report</code></div>"
        )
    if fallback_prices:
        price_notice += (
            '<div class="notice" style="border-left-color:#1f3a5f;background:#eef2f7">'
            "<strong>Some prices came from a second source.</strong> Yahoo did not answer "
            f'for {", ".join(esc(t) for t in fallback_prices)}, so those bars come from '
            "Eastmoney's public HKEX K-line feed instead. Daily open, high, low, close and "
            "volume, unadjusted, the same convention as Yahoo's. Nothing else in this "
            "report changes.</div>"
        )

    prov_rows = "".join(
        "<tr>"
        f"<td>{esc(p['source'])}</td>"
        f"<td>{esc(p['kind'])}</td>"
        f'<td class="num">{p["items"]}</td>'
        f"<td>{esc(p['first'])} to {esc(p['last'])}</td>"
        "</tr>"
        for p in provenance
    )

    bands = meta["sentiment_direction_bands"]
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(meta['exchange'])} sentiment report, {esc(meta['as_of'])}</title>
<style>{CSS}</style>
</head>
<body>
<div class="wrap">
<header>
  <h1>{esc(meta['exchange_name'])}: crowd sentiment and price context</h1>
  <div class="sub">Five tickers, two social sources, {esc(align_meta.get('window_start',''))} to
  {esc(align_meta.get('window_end',''))}. Sorted by mention count, then sentiment score.</div>
  <div class="badges">
    {mode_badge}
    <span class="badge">prices as of {esc(meta['as_of'])}</span>
    <span class="badge">{esc(ticker_badge)}</span>
    <span class="badge">{esc(align_meta.get('mentions',''))}</span>
    <span class="badge">sentiment: {esc(sentiment_meta.get('backend',''))}</span>
    <span class="badge">generated {esc(meta['generated_at'])}</span>
  </div>
</header>
{notice}
{price_notice}
<h2>At a glance</h2>
<div class="cards">{''.join(cards)}</div>

<h2>Signals by ticker</h2>
<table>
  <tr>
    <th class="num">#</th><th>Ticker</th><th class="num">Price</th>
    <th>3-day sentiment</th><th>Direction</th><th>Position in range</th>
    <th class="num">Mentions</th><th class="num">Support</th><th class="num">Resistance</th>
  </tr>
  {''.join(rows)}
</table>

<h2>Prediction check</h2>
{pred_html}

<h2>Ticker detail</h2>
{''.join(details)}

<h2>Where the data came from</h2>
<table style="max-width:820px">
  <tr><th>Source</th><th>Type</th><th class="num">Items</th><th>Dates</th></tr>
  {prov_rows}
</table>

<h2>How these numbers are computed</h2>
<ul class="notes">
  <li><strong>Sentiment.</strong> VADER scores each post and headline, then a small
  Hong Kong finance lexicon scores the Cantonese and Chinese directional terms.
  The two are blended, and both parts are stored per post so any number can be
  traced back. VADER alone reads Chinese text as neutral, which is why the lexicon is there.</li>
  <li><strong>Mentions.</strong> A post counts for a ticker when one of that ticker's
  keywords appears in its title or body.</li>
  <li><strong>Sentiment score.</strong> The 3-day figure weights each session by how much
  chatter it had, so a quiet day counts for less than a loud one.</li>
  <li><strong>Direction.</strong> Bullish at a score of {esc(bands['bullish'])},
  bearish at {esc(bands['bearish'])}, neutral in between.</li>
  <li><strong>Support and resistance.</strong> The lowest low and the highest high of the
  last {esc(meta['support_resistance_window'])} sessions ({esc(meta['support_resistance_method'])}).
  Position is where today's price sits between
  them, as a percentage. This describes recent price behaviour, it is not a forecast,
  and it stops being informative once price makes a new high or a new low.</li>
</ul>

<footer>
  Built by a Python pipeline. Prices from Yahoo Finance's chart API, with Eastmoney's K-line feed as a
  fallback. Social data
  from LIHKG and AAStocks. News from Exa. A research exercise, not investment advice.
</footer>
</div>
</body>
</html>
"""


def run(cfg: dict) -> dict:
    signals_path = utils.DATA_PROCESSED / "signals.json"
    if not signals_path.exists():
        raise PipelineError("signals.json not found. Run extract_signals first.")
    signals_payload = utils.load_json(signals_path)

    scored_path = utils.DATA_PROCESSED / "scored_posts.json"
    sentiment_meta = utils.load_json(scored_path)["meta"] if scored_path.exists() else {}

    align_meta = {}
    aligned_path = utils.DATA_PROCESSED / "aligned_daily.csv"
    if aligned_path.exists():
        import pandas as pd

        frame = pd.read_csv(aligned_path)
        align_meta = {
            "window_start": str(frame["date"].min()),
            "window_end": str(frame["date"].max()),
            "mentions": f"{int(frame['mentions'].sum())} posts aligned",
        }

    prediction = None
    prediction_path = OUTPUT.parent / "prediction.json"
    if prediction_path.exists():
        prediction = utils.load_json(prediction_path)

    provenance = []
    for name, label, kind in (
        ("social_lihkg", "LIHKG", "social posts"),
        ("social_aastocks", "AAStocks", "social posts"),
        ("news", "Exa", "news items"),
    ):
        path = utils.DATA_RAW / f"{name}.json"
        if not path.exists():
            continue
        rows = utils.load_json(path)
        dates = sorted(
            (r.get("created_at") or r.get("published_at") or "")[:10] for r in rows
        )
        dates = [d for d in dates if d]
        provenance.append(
            {
                "source": label,
                "kind": kind,
                "items": len(rows),
                "first": dates[0] if dates else "",
                "last": dates[-1] if dates else "",
            }
        )

    document = build(signals_payload, sentiment_meta, align_meta, prediction,
                     provenance, cfg)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(document, encoding="utf-8")
    size_kb = OUTPUT.stat().st_size / 1024
    log(f"    written      : {utils.rel(OUTPUT)}  ({size_kb:.1f} KB, self-contained)")
    return {"output": utils.rel(OUTPUT), "bytes": OUTPUT.stat().st_size}
