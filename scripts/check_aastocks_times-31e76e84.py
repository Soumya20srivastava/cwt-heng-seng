#!/usr/bin/env python3
"""Check the AAStocks timestamp reader without touching the network.

    python3 scripts/check_aastocks_times.py

Each line is a timestamp as a forum page might print it, and what the pipeline
should read it as. Hong Kong time is +08:00, which is why every expected value
carries that offset.
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline.fetch_social import HK_TZ, parse_post_time  # noqa: E402

# Fixed "now" so the relative cases are stable: 29 December 2026, 19:00 in HK.
NOW = datetime(2026, 12, 29, 19, 0, tzinfo=HK_TZ)

CASES = [
    # what a page prints,                       what it must become
    ("2026-12-11T10:23:00+08:00",               "2026-12-11T10:23+08:00"),
    ("2026-12-11 10:23",                        "2026-12-11T10:23+08:00"),
    ("2026-12-11",                              "2026-12-11T00:00+08:00"),
    ("2026/12/11 10:23",                        "2026-12-11T10:23+08:00"),
    ("2026年12月11日 10:23",                     "2026-12-11T10:23+08:00"),
    ("11/12/2026 10:23",                        "2026-12-11T10:23+08:00"),
    ("12月11日 10:23",                           "2026-12-11T10:23+08:00"),
    ("12-11 10:23",                             "2026-12-11T10:23+08:00"),
    ("3小時前",                                  "2026-12-29T16:00+08:00"),
    ("5分鐘前",                                  "2026-12-29T18:55+08:00"),
    ("今日 09:15",                               "2026-12-29T09:15+08:00"),
    ("昨天 22:00",                               "2026-12-28T22:00+08:00"),
    ("前天",                                     "2026-12-27T00:00+08:00"),
    # A UTC timestamp must not be read as Hong Kong time.
    ("2026-12-29T20:00:00Z",                    "2026-12-30T04:00+08:00"),
    # Nothing usable: these must come back empty, never "today".
    ("",                                        ""),
    ("   ",                                     ""),
    ("posted by a user",                        ""),
    ("0",                                       ""),
]


def main() -> int:
    failures = 0
    for printed, expected in CASES:
        got = parse_post_time(printed, now=NOW)
        ok = got == expected
        if not ok:
            failures += 1
        print(f"{'ok  ' if ok else 'FAIL'}  {printed!r:<32} -> {got!r}"
              + ("" if ok else f"  (expected {expected!r})"))
    print()
    print(f"{len(CASES) - failures}/{len(CASES)} cases pass")
    if failures:
        print("A post whose timestamp cannot be read is dropped, so a failure here "
              "means fewer live AAStocks posts, not a wrong date.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
