# Crowd sentiment and next-day price prediction, HKEX

A Python pipeline that collects what Hong Kong retail investors are saying about
five stocks, scores whether that talk is bullish or bearish, lines it up against
the price, and tests whether the mood predicts the next session's move.

Five tickers, two independent social sources, ten trading days, one self-contained
HTML report.

## What it does

For each of five HKEX tickers it answers three questions:

1. What is the crowd saying today, and how positive or negative is it?
2. Where does price sit relative to its recent range?
3. Does the sentiment carry any signal about the next session, measured honestly
   against a baseline that does nothing clever?

## Tickers and sources

| | |
|---|---|
| Tickers | 0700.HK Tencent, 9988.HK Alibaba, 1810.HK Xiaomi, 1299.HK AIA, 3690.HK Meituan |
| Social sources | LIHKG, and the AAStocks discussion forum while its page exists |
| News source | Exa news search |
| Prices | Daily OHLC via yfinance, 180 calendar days of history |
| Window | 10 trading days of posts |

Two independent social sources is deliberate. One source tells you what a forum
thinks. Two let you compare a forum against a different community, which is where
the interesting disagreement shows up.

## How it works

`run_all.py` is the only entry point and runs nine stages in order.

| # | Stage | Module | What it does |
|---|---|---|---|
| 1 | config | `pipeline/config.py` | Loads `.env` and `configs/hk.json` |
| 2 | fetch_social | `pipeline/fetch_social.py` | Scrapes LIHKG through an Apify actor and AAStocks directly |
| 3 | fetch_news | `pipeline/fetch_news.py` | Pulls recent news per ticker through Exa |
| 4 | fetch_prices | `pipeline/fetch_prices.py` | Downloads daily bars |
| 5 | score_sentiment | `pipeline/score_sentiment.py` | Scores every post and headline |
| 6 | align | `pipeline/align.py` | Maps each post to a ticker and a trading day |
| 7 | extract_signals | `pipeline/extract_signals.py` | One signal record per ticker, including support and resistance |
| 8 | predict | `pipeline/predict.py` | Logistic regression on aligned daily features |
| 9 | report | `pipeline/report.py` | Renders the self-contained HTML report |

Each stage writes a file the next one reads, so any stage can be re-run alone:

```
python3 run_all.py --stage score_sentiment
python3 run_all.py --list-stages
```

## Sentiment

The default scorer is VADER, which runs offline, needs no key and costs nothing.

VADER is an English lexicon, and LIHKG and AAStocks posts are written in Cantonese
and Hong Kong Chinese, so VADER scores most of them as exactly neutral. Used alone
it would quietly turn a Chinese forum into "no signal".

So a second scorer runs alongside it: a small local lexicon of the Chinese
financial terms that actually carry direction on these boards (升, 插水, 睇好,
沽空, 爆煲 and similar). The two scores are blended, and both are stored per post,
so any number in the report can be traced back to the posts that produced it.

This is the honest weak point of a free, keyless setup. A Chinese or multilingual
language model would do this properly, and that is the first thing to upgrade.

## Prediction

Features are built per ticker per day from information available at that session's
close only: mean sentiment, log mention count, sentiment weighted by volume, the
ratio of positive to negative, and the previous session's return.

The model is logistic regression, written directly in numpy so the mechanics stay
visible and the dependency list stays short.

Two decisions make the accuracy number mean something:

- **Time-based split.** Train on the earlier sessions, test on the later ones,
  never shuffled. Shuffling rows that sit one day apart leaks the answer.
- **Scaling fitted on training rows only**, then applied to the test rows.

The result is reported against a naive baseline that always predicts the most
common direction seen in training. If the model cannot beat that baseline, the
report says so rather than presenting the number as a result.

## Support and resistance

Rolling 20-session high and low. It says where price has recently stopped falling
and stopped rising. It is not a forecast, and it breaks by construction when price
makes a new high or low, because the level then sits at the edge of the window.

## Running it

Requires Python 3.10 or newer. On Windows, use WSL2 with Ubuntu.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-live.txt
cp .env.example .env
```

Then fill in `.env`:

```
CWT_MODE=live
APIFY_TOKEN=...
APIFY_LIHKG_ACTOR=...
EXA_API_KEY=...
CWT_LOOKBACK_DAYS=10
CWT_PRICE_HISTORY_DAYS=180
```

`.env` is gitignored. Both keys run on free tiers: Apify gives monthly platform
credit with no card required and pauses when it runs out, and Exa includes free
credits.

```bash
python3 run_all.py
```

Set `CWT_MODE=sample` to run end to end on bundled sample data with no keys and
no network, which is useful for checking a change without spending anything.

## Outputs

| File | What it is |
|---|---|
| `reports/report.html` | Self-contained report, no CDN or external assets, so it can be attached or forwarded as one file |
| `reports/prediction.json` | Accuracy, baseline, confusion counts and the features used |
| `data/processed/signals.json` | One signal record per ticker |
| `data/processed/aligned_daily.csv` | The aligned daily table the model trains on |

The report carries a banner when it was built from sample data, and a status per
source in the provenance table, so a sample run and a partly live run both say so
in the report itself rather than only in the console.

## Results

The live run in `reports/report.html` covers five tickers with prices as of the
run date. Accuracy and baseline are reported side by side in `reports/prediction.json`
and in the accuracy table at the bottom of the report.

On a window this short the number is thin, and the pipeline says so: `predict.py`
warns when the test set has fewer than 30 rows or when it is running on sample
data. Ten trading days is enough to demonstrate the method end to end, not enough
to conclude that sentiment predicts anything. The honest reading is stated in the
report rather than hidden.

Two things about that run are worth stating plainly, because a report that
overstates its own inputs is worse than no report.

AAStocks' public discussion forum is gone: the URL in `configs/hk.json` now
redirects to AAStocks' "page not found" page. It also never worked properly
before that. The fetcher left each post's `created_at` empty, and the align stage
maps a post to a trading session by its date, so a live AAStocks post could not
have been placed on the timeline even if one had been fetched. Both are fixed:
the fetcher now reads the post's own timestamp off the page, and a post with no
readable timestamp is dropped rather than dated by guesswork. Because the forum
page is gone, the source is now reported as **unavailable** for the run.

The pipeline used to fill that hole with `data/sample/social_aastocks.json`
without saying so, which is how a live run came to carry a green LIVE DATA
badge while 54 of its 112 aligned posts were bundled sample text. That fallback
is gone. Every fetch stage records what it actually got, and the report shows a
status per source (live, sample, unavailable) plus a headline badge for the real
mix, so a sample file can no longer pass as a live fetch.

LIHKG also rate-limits unauthenticated scraping, so the number of live posts per
run moves around. The pipeline logs item counts per source, and the report's
provenance table repeats them, so the mix is visible rather than assumed.

## What I would add with more time

- More history. Six to twelve months of posts so the model has something to learn
  from, which is the single biggest improvement available.
- A Chinese or Korean language model for sentiment instead of a hand-built lexicon.
- A second exchange, since the pipeline shape is exchange-agnostic and only the
  fetchers are Hong Kong specific.
- More sources per exchange: X, Reddit, Telegram, broker commentary.
- Deduplication and bot filtering, and user reputation weighting.
- A backtest with transaction costs, which is the only way to know whether any of
  this survives contact with a spread.

## Layout

```
configs/hk.json          tickers, keywords, sources, model settings
pipeline/                the nine stages
scripts/                 helper scripts
data/sample/             bundled sample data, no keys needed
data/raw/                fetched data, gitignored
data/processed/          intermediate tables, gitignored
reports/                 generated report and prediction
run_all.py               entry point
```
