#!/usr/bin/env python3
"""Run the whole pipeline, or one stage of it.

    python run_all.py                  # offline sample run, no keys, no cost
    python run_all.py --live           # real scraping, needs keys in .env
    python run_all.py --stage align    # one stage only
    python run_all.py --list-stages    # show the stages

Every stage reads files from data/ and writes files to data/, so re-running one
stage on its own is always safe.
"""
from __future__ import annotations

import argparse
import sys
import traceback
from datetime import datetime

from pipeline import (
    align,
    config,
    extract_signals,
    fetch_news,
    fetch_prices,
    fetch_social,
    predict,
    report,
    score_sentiment,
    utils,
)
from pipeline.utils import PipelineError, Timer, log

STAGES = [
    ("config", config, "resolve the config file and .env"),
    ("fetch_social", fetch_social, "LIHKG + AAStocks posts"),
    ("fetch_news", fetch_news, "Exa news search"),
    ("fetch_prices", fetch_prices, "yfinance daily prices"),
    ("score_sentiment", score_sentiment, "score every text"),
    ("align", align, "text and price on one row per ticker-day"),
    ("extract_signals", extract_signals, "per-ticker signals, support and resistance"),
    # predict runs before report so the HTML can carry the accuracy comparison
    # instead of an empty section on a first run.
    ("predict", predict, "logistic regression against a naive baseline"),
    ("report", report, "self-contained HTML report"),
]
STAGE_MAP = {name: (module, blurb) for name, module, blurb in STAGES}


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="CrowdWisdomTrading sentiment pipeline",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python run_all.py                 offline sample run\n"
            "  python run_all.py --live          real data, needs keys in .env\n"
            "  python run_all.py --stage align   run one stage\n"
        ),
    )
    parser.add_argument("--live", action="store_true",
                        help="turn on live fetching (same as CWT_MODE=live in .env)")
    parser.add_argument("--config", default="configs/hk.json",
                        help="path to a config file (default: configs/hk.json)")
    parser.add_argument("--stage", help="run a single stage by name")
    parser.add_argument("--list-stages", action="store_true", help="list stage names")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)

    if args.list_stages:
        log("Stages, in order:")
        for i, (name, _module, blurb) in enumerate(STAGES, start=1):
            log(f"  {i}. {name:<16} {blurb}")
        return 0

    utils.load_env()
    utils.ensure_dirs()

    if args.live:
        import os

        os.environ["CWT_MODE"] = "live"

    if args.stage and args.stage not in STAGE_MAP:
        log(f"Unknown stage {args.stage!r}. Use --list-stages to see the names.")
        return 2

    plan = [(args.stage, STAGE_MAP[args.stage][0], STAGE_MAP[args.stage][1])] \
        if args.stage else STAGES

    started = datetime.now()
    log("=" * 72)
    log("  CrowdWisdomTrading sentiment pipeline")
    log(f"  started {started:%Y-%m-%d %H:%M:%S}")
    log("=" * 72)

    # Load the config file up front. The config stage then resolves it.
    import json
    from pathlib import Path

    config_path = Path(args.config)
    if not config_path.exists():
        log(f"Config file not found: {config_path}")
        log("  Fix: run from the project folder, or pass --config configs/hk.json")
        return 2
    raw_config = json.loads(config_path.read_text(encoding="utf-8"))

    # A single-stage run still needs the resolved config, so resolve it quietly.
    if args.stage and args.stage != "config":
        try:
            cfg = config.run(raw_config)
        except PipelineError as exc:
            log("")
            log(f"Cannot start: {exc}")
            return 1
    else:
        cfg = None

    timings: list[tuple[str, float]] = []
    log_path = utils.REPORTS / "run_log.txt"
    log_lines: list[str] = []

    def emit(line: str = "") -> None:
        log(line)
        log_lines.append(line)

    for index, (name, module, blurb) in enumerate(plan, start=1):
        emit("")
        emit(f"[{index}/{len(plan)}] {name}  ({blurb})")
        emit("-" * 72)
        with Timer() as timer:
            try:
                if name == "config":
                    result = module.run(raw_config)
                    cfg = result
                else:
                    if cfg is None:
                        cfg = config.run(raw_config)
                    module.run(cfg)
            except PipelineError as exc:
                emit("")
                emit("STOPPED: " + str(exc).splitlines()[0])
                for line in str(exc).splitlines()[1:]:
                    emit(line)
                _write_log(log_path, log_lines, started, timings, name, error=True)
                return 1
            except Exception:
                emit("")
                emit("Unexpected error in this stage. Full traceback:")
                for line in traceback.format_exc().splitlines():
                    emit("  " + line)
                _write_log(log_path, log_lines, started, timings, name, error=True)
                return 1
        timings.append((name, timer.seconds))
        emit(f"  done in {timer.seconds:.2f}s")

    total = (datetime.now() - started).total_seconds()
    emit("")
    emit("=" * 72)
    emit("  Finished")
    emit("=" * 72)
    for name, seconds in timings:
        emit(f"  {name:<16} {seconds:6.2f}s")
    emit(f"  {'TOTAL':<16} {total:6.2f}s")
    emit("")
    emit("Outputs:")
    emit(f"  report          {utils.rel(utils.REPORTS / 'report.html')}")
    emit(f"  prediction      {utils.rel(utils.REPORTS / 'prediction.json')}")
    emit(f"  signals         {utils.rel(utils.DATA_PROCESSED / 'signals.json')}")
    emit(f"  aligned data    {utils.rel(utils.DATA_PROCESSED / 'aligned_daily.csv')}")
    emit("")
    emit("Open the report:")
    emit("  Linux / WSL :  explorer.exe reports/report.html")
    emit("  macOS       :  open reports/report.html")
    emit("  Windows     :  start reports\\report.html")
    if cfg and cfg.get("mode") == "sample":
        emit("")
        emit("This was the SAMPLE run: bundled data, no network, no keys, no cost.")
        emit("To use real data, put your keys in .env, set CWT_MODE=live,")
        emit("then run:  python run_all.py --live")

    _write_log(log_path, log_lines, started, timings, None)
    return 0


def _write_log(path, lines, started, timings, failed_stage, error=False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    footer = ["", f"exit: {'error in ' + failed_stage if error else 'ok'}"]
    if timings:
        footer.append("timings: " + ", ".join(f"{n} {s:.2f}s" for n, s in timings))
    path.write_text("\n".join(lines + footer) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
