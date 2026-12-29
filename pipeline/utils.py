"""Shared helpers: paths, file IO, logging, environment loading.

Nothing in here talks to the network.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DATA_RAW = ROOT / "data" / "raw"
DATA_SAMPLE = ROOT / "data" / "sample"
DATA_PROCESSED = ROOT / "data" / "processed"
REPORTS = ROOT / "reports"


class PipelineError(RuntimeError):
    """Something the user can fix: a missing key, a missing file, bad config."""


def ensure_dirs() -> None:
    for d in (DATA_RAW, DATA_PROCESSED, REPORTS):
        d.mkdir(parents=True, exist_ok=True)


def load_env() -> None:
    """Load .env into os.environ. Real environment variables win.

    python-dotenv is a dependency, but the fallback parser means the pipeline
    still starts if the install half-finished.
    """
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    try:
        from dotenv import load_dotenv  # type: ignore

        load_dotenv(dotenv_path=env_path, override=False)
        return
    except Exception:
        pass
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def env(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip()


def require_env(key: str, purpose: str) -> str:
    """Return an env var or raise with a message that says what to do."""
    value = env(key)
    if not value:
        raise PipelineError(
            f"Missing {key}. It is needed for {purpose}.\n"
            f"  Fix: open .env in this folder and set {key}=<your key>.\n"
            f"  Then re-run:  python run_all.py --live\n"
            f"  Keys are read from .env only. Nothing is hardcoded."
        )
    return value


def mask(value: str) -> str:
    """Describe a secret without revealing it."""
    if not value:
        return "not set"
    return f"set (length {len(value)})"


def load_json(path: Path):
    if not path.exists():
        raise PipelineError(
            f"Expected input file not found: {path}\n"
            f"  Fix: run the earlier stage first, or run the whole pipeline:\n"
            f"       python run_all.py"
        )
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def save_json(path: Path, payload) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    return path


def log(message: str = "") -> None:
    print(message, flush=True)


def rel(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


class Timer:
    """Context manager that records how long a stage took."""

    def __init__(self) -> None:
        self.seconds = 0.0

    def __enter__(self):
        self._start = time.perf_counter()
        return self

    def __exit__(self, *exc) -> None:
        self.seconds = time.perf_counter() - self._start
