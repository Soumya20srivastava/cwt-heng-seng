"""Stage 5: score_sentiment.

Input:  data/raw/social_lihkg.json, data/raw/social_aastocks.json, data/raw/news.json
Output: data/processed/scored_posts.json

Default backend is VADER: it ships a lexicon inside the package, runs offline,
needs no key and costs nothing. That is what makes the first run free.

Why there is a second scorer next to VADER
------------------------------------------
VADER is an English lexicon. LIHKG and AAStocks posts are written in Cantonese
and Hong Kong Chinese, so VADER scores most of them as exactly 0.0 (neutral).
Using it alone would quietly turn a Chinese forum into "no signal". So the
Chinese financial terms that actually carry direction in these forums (升, 插水,
睇好, 沽空, 爆煲 ...) are scored by a small local lexicon as well, and the two
scores are blended. Both parts are recorded per post, so the number is auditable
and you can say in the report exactly how it was produced.

This is the honest weak point of a free, keyless setup, and the hook below is
where a free LLM fixes it properly.
"""
from __future__ import annotations

import re

from . import utils
from .utils import PipelineError, log

OUTPUT = utils.DATA_PROCESSED / "scored_posts.json"
NEUTRAL_BAND = 0.15

# ---------------------------------------------------------------------------
# Hong Kong retail-forum sentiment lexicon. Weights are hand-set: 1.0 is a
# plain directional word, up to ~1.7 for strongly loaded slang.
# ---------------------------------------------------------------------------
BULLISH = {
    # Cantonese / Chinese
    "爆升": 1.7, "大升": 1.6, "急升": 1.5, "上升": 1.2, "升": 1.0,
    "反彈": 1.3, "突破": 1.4, "新高": 1.5, "睇好": 1.6, "看好": 1.5,
    "買入": 1.1, "加倉": 1.2, "撈底": 1.1, "撈貨": 0.9, "追貨": 1.0,
    "強勢": 1.3, "好消息": 1.4, "利好": 1.5, "牛市": 1.7, "上望": 1.2,
    "造好": 1.1, "亮麗": 1.2, "超預期": 1.4, "回購": 1.0, "派息": 0.8,
    "盈利": 0.8, "增長": 0.8, "賺錢": 1.0, "反攻": 1.2,
    # English
    "record high": 1.5, "rally": 1.2, "rallying": 1.2, "surge": 1.4,
    "soar": 1.5, "soars": 1.5, "beat": 1.2, "beats": 1.2, "upgrade": 1.4,
    "bullish": 1.5, "outperform": 1.3, "rebound": 1.2, "gain": 1.0,
    "gains": 1.0, "growth": 0.8, "profit": 0.8, "buyback": 1.0,
}

BEARISH = {
    # Cantonese / Chinese
    "插水": 1.6, "大跌": 1.6, "急跌": 1.5, "跌穿": 1.4, "下跌": 1.2,
    "跌": 1.0, "新低": 1.5, "睇淡": 1.6, "看淡": 1.5, "沽空": 1.4,
    "沽": 1.1, "減倉": 1.1, "減持": 1.2, "熊市": 1.7, "壞消息": 1.4,
    "利淡": 1.5, "恐慌": 1.6, "蟹貨": 1.3, "爆煲": 1.7, "停牌": 1.5,
    "裁員": 1.3, "見頂": 1.3, "走資": 1.3, "弱勢": 1.3, "虧損": 1.3,
    "套牢": 1.2, "拖累": 1.0, "罰款": 1.1, "調查": 0.8, "見紅": 0.9,
    # English
    "record low": 1.5, "plunge": 1.5, "plunges": 1.5, "slump": 1.3,
    "crash": 1.6, "miss": 1.2, "misses": 1.2, "downgrade": 1.4,
    "bearish": 1.5, "underperform": 1.3, "lawsuit": 1.1, "probe": 1.0,
    "layoffs": 1.2, "weak": 1.0, "loss": 1.0, "losses": 1.0, "drop": 1.1,
    "falls": 1.0, "selloff": 1.4,
}

LEXICON: dict[str, float] = {**BULLISH, **{k: -v for k, v in BEARISH.items()}}

_VADER = None


def _vader():
    global _VADER
    if _VADER is None:
        try:
            from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
        except ImportError as exc:
            raise PipelineError(
                "vaderSentiment is not installed.\n"
                "  Fix: pip install -r requirements.txt"
            ) from exc
        _VADER = SentimentIntensityAnalyzer()
    return _VADER


def lexicon_score(text: str) -> tuple[float, list[list]]:
    """Score text with the HK finance lexicon.

    Longest terms are matched first and then blanked out, so 大跌 is not also
    counted as 跌 and 上升 is not also counted as 升.
    """
    work = text.lower()
    total = 0.0
    hits: list[list] = []
    for term in sorted(LEXICON, key=len, reverse=True):
        if term.isascii():
            pattern = rf"(?<![a-z]){re.escape(term)}(?![a-z])"
            found = len(re.findall(pattern, work))
            if found:
                work = re.sub(pattern, " ", work)
        else:
            found = work.count(term)
            if found:
                work = work.replace(term, " ")
        if found:
            weight = LEXICON[term]
            total += weight * found
            hits.append([term, found, weight])
    # Squash into (-1, 1) so one hysterical post cannot dominate a day.
    norm = total / (abs(total) + 2.0) if total else 0.0
    return norm, hits


def score_text(text: str, backend: str = "vader", lexicon_boost: bool = True) -> dict:
    if backend == "llm":
        return score_with_llm(text)

    vader_compound = _vader().polarity_scores(text)["compound"] if text else 0.0
    lex, hits = lexicon_score(text) if lexicon_boost else (0.0, [])

    if hits:
        compound = 0.35 * vader_compound + 0.65 * lex
    else:
        compound = vader_compound
    compound = max(-1.0, min(1.0, compound))

    if compound >= NEUTRAL_BAND:
        label = "positive"
    elif compound <= -NEUTRAL_BAND:
        label = "negative"
    else:
        label = "neutral"

    return {
        "compound": round(compound, 4),
        "label": label,
        "vader": round(vader_compound, 4),
        "lexicon": round(lex, 4),
        "lexicon_hits": hits,
        "backend": "vader+hk_lexicon" if hits else "vader",
    }


# ===========================================================================
# HOOK: replace VADER with a free LLM
# ===========================================================================
# Set  "sentiment": {"backend": "llm"}  in configs/hk.json and this is called
# instead. It is deliberately not implemented, because which free model you use
# is your call and hardcoding one would break on a quota change.
#
# Two free routes worth knowing:
#   1. A local model through Ollama (https://ollama.com). Free, offline after
#      the first pull, no key, no rate limit. Good default for an assessment.
#   2. A hosted free tier (Groq, Google AI Studio). Fast, needs a key, has a
#      daily cap. Fine for 10 days of posts.
#
# Whatever you pick, the contract is one dict per text, same shape as above:
#   {"compound": float in [-1, 1], "label": "positive"|"neutral"|"negative"}
# Batch the posts (50 to 100 per request), ask for JSON only, and keep the
# prompt asking for a number in [-1, 1]. Then everything downstream, including
# the report and the prediction, keeps working unchanged.
# ===========================================================================
def score_with_llm(text: str) -> dict:
    raise PipelineError(
        "sentiment.backend is set to 'llm' but score_with_llm() is not implemented.\n"
        "  Open pipeline/score_sentiment.py and fill in the hook above: send the\n"
        "  text to your model, get a number in [-1, 1] back, return it as\n"
        "  {'compound': ..., 'label': ...}.\n"
        "  To go back to the free offline scorer set\n"
        "  \"sentiment\": {\"backend\": \"vader\"} in configs/hk.json."
    )


def run(cfg: dict) -> dict:
    sentiment_cfg = cfg.get("sentiment", {})
    backend = sentiment_cfg.get("backend", "vader")
    boost = bool(sentiment_cfg.get("lexicon_boost", True))
    log(f"  backend       : {backend}" + (" + HK finance lexicon" if boost else ""))

    items: list[dict] = []
    for name in ("social_lihkg", "social_aastocks"):
        path = utils.DATA_RAW / f"{name}.json"
        if not path.exists():
            continue
        for post in utils.load_json(path):
            items.append({**post, "kind": "social"})
    news_path = utils.DATA_RAW / "news.json"
    if news_path.exists():
        for article in utils.load_json(news_path):
            items.append(
                {
                    **article,
                    "kind": "news",
                    "body": article.get("snippet", ""),
                    "reactions": 0,
                    "replies": 0,
                }
            )
    if not items:
        raise PipelineError(
            "No posts or articles to score. Run the fetch stages first."
        )

    scored = []
    for item in items:
        text = f"{item.get('title','')} {item.get('body','')}".strip()
        result = score_text(text, backend=backend, lexicon_boost=boost)
        scored.append({**item, "sentiment": result})

    compounds = [s["sentiment"]["compound"] for s in scored]
    with_hits = sum(1 for s in scored if s["sentiment"]["lexicon_hits"])
    labels = {"positive": 0, "neutral": 0, "negative": 0}
    for s in scored:
        labels[s["sentiment"]["label"]] += 1

    payload = {
        "meta": {
            "backend": backend,
            "lexicon_boost": boost,
            "count": len(scored),
            "with_lexicon_hits": with_hits,
            "labels": labels,
            "mean_compound": round(sum(compounds) / len(compounds), 4),
            "neutral_band": NEUTRAL_BAND,
        },
        "items": scored,
    }
    utils.save_json(OUTPUT, payload)

    log(f"    scored       : {len(scored)} texts  -> {utils.rel(OUTPUT)}")
    log(f"    labels       : {labels['positive']} positive, "
        f"{labels['neutral']} neutral, {labels['negative']} negative")
    log(f"    lexicon hits : {with_hits}/{len(scored)} texts "
        f"({100*with_hits/len(scored):.0f}%)")
    return payload["meta"]
