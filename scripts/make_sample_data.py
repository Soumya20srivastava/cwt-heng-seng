#!/usr/bin/env python3
"""Regenerate data/sample/*.json (the bundled offline data).

You do not need to run this to use the pipeline. It is here so the sample data
is not a black box: it shows exactly what the bundled posts are.

IMPORTANT
---------
The prices in data/sample/prices.csv are a real HKEX snapshot pulled on
2026-12-29. The social posts and news items are SYNTHETIC. They were written to
look and behave like the real sources so the pipeline can be exercised offline,
but nobody said them. Sentiment in this data is generated independently of the
price moves on purpose: the prediction stage is therefore expected to land at
roughly coin-flip accuracy on a sample run. That is the correct, honest result
for fake data, and it is a useful check that the baseline comparison works.

Usage:  python scripts/make_sample_data.py
"""
from __future__ import annotations

import json
import random
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "data" / "sample"
RNG = random.Random(20261229)

TICKERS = [
    ("0700.HK", "騰訊"),
    ("9988.HK", "阿里"),
    ("3690.HK", "美團"),
    ("1810.HK", "小米"),
    ("1299.HK", "友邦"),
]
# Tencent and Alibaba are the loudest names in a Hong Kong retail forum.
WEIGHTS = [0.32, 0.26, 0.18, 0.15, 0.09]

LIHKG_BULL_TITLES = [
    "{n}今日好強，睇嚟要突破",
    "有冇人同我一樣撈底{n}",
    "{n}呢個位應該係支持位",
    "{n}上望舊年高位，唔好走雞",
    "加倉{n}，等反彈",
    "{n}好消息出咗，明天爆升",
    "睇好{n}，基本面冇變",
    "{n}回購消息，值得追",
]
LIHKG_BULL_BODIES = [
    "成交量咁大，應該有資金入場。突破咗個阻力位就唔同講法。",
    "跌到呢度已經好抵，我開始撈底，慢慢加倉。",
    "大行出報告上調目標價，睇好後市。",
    "利好消息一單接一單，短期睇好。",
    "反彈開始咗，唔好再等。強勢股追得過。",
    "回購加派息，股東有錢賺，好消息。",
    "低位橫行咗幾日，今日終於造好，上望下一個阻力。",
    "呢隻我睇好長線，業績超預期。",
]
LIHKG_BEAR_TITLES = [
    "{n}跌穿支持，唔好接刀",
    "睇淡{n}，資金走緊",
    "{n}呢排好弱，蟹貨好多",
    "沽空{n}，等插水",
    "{n}壞消息，業績差過預期",
    "有冇人走咗{n}？",
    "{n}見頂啦，小心",
    "減持{n}，唔想再等",
]
LIHKG_BEAR_BODIES = [
    "成交細咗，冇人接貨，跌穿位就爆。",
    "業績差過預期，大行下調目標價，睇淡。",
    "資金流走，弱勢股唔好掂，沽空等插水。",
    "好多蟹貨係高位套牢，一有反彈就走人。",
    "負面新聞出咗，市場恐慌。",
    "監管調查未完，利淡因素未消化。",
    "跌勢未止，新低一浪低一浪，唔好撈底。",
    "裁員消息出咗，短期睇淡。",
]
LIHKG_NEUTRAL_TITLES = [
    "{n}今日成交一般",
    "問下{n}派息幾時",
    "{n}呢個位橫行幾耐？",
    "有冇人知{n}幾時出業績",
    "{n}同業比較",
    "新手問：{n}值唔值長揸",
]
LIHKG_NEUTRAL_BODIES = [
    "冇乜方向，等業績出咗先算。",
    "成交量同平時差不多，觀望。",
    "想問下派息紀錄，多謝。",
    "價位唔上唔落，等消息。",
    "睇圖都係橫行，暫時唔郁。",
    "多謝師兄解答，我再研究下。",
]

AASTOCKS_BULL_TITLES = [
    "{n}獲大行上調評級",
    "{n}季度盈利增長勝預期",
    "{n}宣布回購計劃",
    "{n}新業務增長強勁",
    "{n}股價突破阻力",
]
AASTOCKS_BULL_BODIES = [
    "券商報告指目標價上調，維持買入評級，看好中長線表現。",
    "盈利按年增長，毛利率改善，管理層指引樂觀。",
    "公司宣布回購，市場反應正面，成交增加。",
    "新業務收入增長強勁，帶動整體表現造好。",
    "技術走勢突破阻力位，成交量配合，上望更高水平。",
]
AASTOCKS_BEAR_TITLES = [
    "{n}遭大行下調目標價",
    "{n}盈利倒退，毛利率受壓",
    "{n}面對監管調查",
    "{n}股價跌穿重要支持",
    "{n}宣布裁員重組",
]
AASTOCKS_BEAR_BODIES = [
    "報告下調評級至中性，指增長放緩，短期受壓。",
    "盈利按年倒退，成本上升拖累毛利率，表現弱勢。",
    "監管機構展開調查，不明朗因素增加，市場恐慌。",
    "股價跌穿支持位，技術走勢轉弱，成交放大。",
    "重組計劃涉及裁員，市場憂慮前景，股價下跌。",
]
AASTOCKS_NEUTRAL_TITLES = [
    "{n}股東周年大會通告",
    "{n}董事會會議日期",
    "{n}月度經營數據公布",
    "{n}股份過戶登記安排",
]
AASTOCKS_NEUTRAL_BODIES = [
    "公司公布董事會會議日期，屆時審議中期業績。",
    "月度經營數據與上月相若，未見明顯變化。",
    "股份過戶登記手續安排，詳情見公告。",
    "股東周年大會將於下月舉行，議程已刊發。",
]

NEWS = [
    ("Tencent shares climb as gaming revenue beats forecasts", "reuters.com", "0700.HK", "positive"),
    ("Tencent buyback programme expanded for the fourth quarter", "scmp.com", "0700.HK", "positive"),
    ("China gaming approvals slow, Tencent pipeline in focus", "bloomberg.com", "0700.HK", "negative"),
    ("Tencent cloud unit reports steady growth in enterprise deals", "hket.com", "0700.HK", "positive"),
    ("Alibaba restructures cloud division amid margin pressure", "reuters.com", "9988.HK", "neutral"),
    ("Alibaba's Taobao campaign lifts quarterly gross merchandise value", "scmp.com", "9988.HK", "positive"),
    ("Alibaba faces fresh antitrust scrutiny over platform fees", "ft.com", "9988.HK", "negative"),
    ("Alibaba extends share repurchase, signalling confidence", "aastocks.com", "9988.HK", "positive"),
    ("Meituan delivery orders grow but discounts hit margins", "reuters.com", "3690.HK", "neutral"),
    ("Meituan expands instant retail network into smaller cities", "scmp.com", "3690.HK", "positive"),
    ("Meituan slips as competition in food delivery intensifies", "bloomberg.com", "3690.HK", "negative"),
    ("Xiaomi EV deliveries hit a monthly record", "reuters.com", "1810.HK", "positive"),
    ("Xiaomi smartphone shipments recover in mainland China", "counterpointresearch.com", "1810.HK", "positive"),
    ("Xiaomi EV unit still loss making, analysts note cash burn", "bloomberg.com", "1810.HK", "negative"),
    ("AIA new business value rises on mainland demand", "reuters.com", "1299.HK", "positive"),
    ("AIA Hong Kong sales steady as mainland visitors return", "scmp.com", "1299.HK", "positive"),
    ("AIA downgraded as rate outlook squeezes spreads", "ft.com", "1299.HK", "negative"),
    ("Hang Seng Index ends higher on tech strength", "hket.com", "0700.HK", "positive"),
    ("Southbound flows pick up as mainland funds buy HK tech", "aastocks.com", "9988.HK", "positive"),
    ("Hong Kong stocks slip as property concerns weigh", "scmp.com", "1299.HK", "negative"),
    ("騰訊遊戲收入勝預期，股價造好", "hket.com", "0700.HK", "positive"),
    ("阿里巴巴雲業務重組，市場觀望", "aastocks.com", "9988.HK", "neutral"),
    ("美團外賣補貼戰持續，毛利率受壓", "hket.com", "3690.HK", "negative"),
    ("小米汽車交付創新高", "aastocks.com", "1810.HK", "positive"),
    ("友邦新業務價值增長，獲大行看好", "hket.com", "1299.HK", "positive"),
    ("騰訊遭下調目標價，監管不明朗", "aastocks.com", "0700.HK", "negative"),
    ("美團即時零售擴張，訂單增長強勁", "scmp.com", "3690.HK", "positive"),
    ("小米手機出貨回升，市佔率改善", "aastocks.com", "1810.HK", "positive"),
    ("友邦股價跌穿支持，息口憂慮", "hket.com", "1299.HK", "negative"),
    ("恒指高開，科技股領漲", "aastocks.com", "0700.HK", "positive"),
]


def trading_days() -> list[str]:
    import csv

    with (SAMPLE / "prices.csv").open(encoding="utf-8") as fh:
        days = sorted({row["date"] for row in csv.DictReader(fh)})
    # The last 10 sessions that still have a following session to label against.
    return days[-11:-1]


def pick_ticker() -> tuple[str, str]:
    return RNG.choices(TICKERS, weights=WEIGHTS, k=1)[0]


# Mood is not independent post by post in a real forum: one bad day for a stock
# produces a page of bearish threads. So each (ticker, day) gets its own mood
# bias, drawn at random. That clustering makes the data look like a forum, and
# it is still independent of the price moves, which is the point.
_MOOD_BIAS: dict[tuple[str, str], list[float]] = {}
_MOODS = ["bull", "bear", "neutral"]


def mood_for(ticker: str, day: str) -> str:
    key = (ticker, day)
    if key not in _MOOD_BIAS:
        dominant = RNG.choice(_MOODS)
        weights = [0.30, 0.35, 0.35]
        weights[_MOODS.index(dominant)] = 0.62
        _MOOD_BIAS[key] = weights
    return RNG.choices(_MOODS, weights=_MOOD_BIAS[key], k=1)[0]


def make_post(source: str, day: str, seq: int) -> dict:
    ticker, short = pick_ticker()
    mood = mood_for(ticker, day)

    if source == "lihkg":
        pool = {
            "bull": (LIHKG_BULL_TITLES, LIHKG_BULL_BODIES),
            "bear": (LIHKG_BEAR_TITLES, LIHKG_BEAR_BODIES),
            "neutral": (LIHKG_NEUTRAL_TITLES, LIHKG_NEUTRAL_BODIES),
        }[mood]
    else:
        pool = {
            "bull": (AASTOCKS_BULL_TITLES, AASTOCKS_BULL_BODIES),
            "bear": (AASTOCKS_BEAR_TITLES, AASTOCKS_BEAR_BODIES),
            "neutral": (AASTOCKS_NEUTRAL_TITLES, AASTOCKS_NEUTRAL_BODIES),
        }[mood]

    title = RNG.choice(pool[0]).format(n=short)
    body = RNG.choice(pool[1])
    if RNG.random() < 0.18:
        body = body + " " + RNG.choice(pool[1])

    hour = RNG.randint(8, 22)
    minute = RNG.choice([0, 7, 12, 23, 31, 44, 52])
    stamp = f"{day}T{hour:02d}:{minute:02d}:00+08:00"

    if source == "lihkg":
        post_id = f"lihkg-{day.replace('-', '')}-{seq:03d}"
        url = f"https://lihkg.com/thread/{1700000 + seq}"
        reactions = RNG.choice([0, 1, 2, 3, 5, 8, 13, 21, 34, 55])
        replies = RNG.choice([0, 1, 2, 4, 7, 11, 18, 26, 40])
    else:
        post_id = f"aastocks-{day.replace('-', '')}-{seq:03d}"
        url = f"http://www.aastocks.com/tc/stocks/forum/post/{88000 + seq}"
        reactions = RNG.choice([0, 0, 1, 2, 3, 6, 9])
        replies = RNG.choice([0, 0, 1, 2, 3, 5, 8])

    return {
        "post_id": post_id,
        "ticker": ticker,
        "title": title,
        "body": body,
        "created_at": stamp,
        "url": url,
        "reactions": reactions,
        "replies": replies,
    }


def main() -> None:
    days = trading_days()
    print(f"trading days used: {days[0]} to {days[-1]} ({len(days)})")

    # Weekend posts: written when the market is shut, they belong to the
    # preceding session once the pipeline aligns them.
    extra_days = ["2026-12-13", "2026-12-20"]

    for source, per_day in (("lihkg", 7), ("aastocks", 5)):
        posts = []
        seq = 0
        for day in days:
            for _ in range(per_day):
                seq += 1
                posts.append(make_post(source, day, seq))
        for day in extra_days:
            for _ in range(2):
                seq += 1
                posts.append(make_post(source, day, seq))
        posts.sort(key=lambda p: (p["created_at"], p["post_id"]))
        path = SAMPLE / f"social_{source}.json"
        path.write_text(json.dumps(posts, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{path.name}: {len(posts)} posts")

    articles = []
    start = datetime.fromisoformat(days[0] + "T08:00:00")
    for index, (title, domain, ticker, _mood) in enumerate(NEWS):
        published = start + timedelta(
            days=(index * 7) % len(days), hours=RNG.randint(0, 9)
        )
        articles.append(
            {
                "source": "exa",
                "ticker": ticker,
                "title": title,
                "url": f"https://www.{domain}/markets/hk/{2000 + index}",
                "published_at": published.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
                "snippet": f"{title}. Full article on {domain}. (Synthetic sample text for the offline demo run.)",
                "domain": domain,
            }
        )
    articles.sort(key=lambda a: a["published_at"])
    path = SAMPLE / "news.json"
    path.write_text(json.dumps(articles, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{path.name}: {len(articles)} articles")


if __name__ == "__main__":
    main()
