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


# ---------------------------------------------------------------------------
# Per-source fetch status.
#
# Every fetch stage records what it actually got, so the report can say which
# sources were live, which were sample data and which were not available. This
# is what stops a bundled sample file being mistaken for a live result.
# status is one of: "live", "sample", "unavailable".
# ---------------------------------------------------------------------------
STATUS_FILE = DATA_PROCESSED / "source_status.json"


def reset_source_status(mode: str) -> None:
    """Start a fresh status file at the beginning of a run."""
    from datetime import datetime, timezone

    save_json(
        STATUS_FILE,
        {
            "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "mode": mode,
            "sources": {},
        },
    )


def record_source_status(key: str, **fields) -> None:
    """Merge one source's outcome into the run's status file."""
    payload = load_source_status()
    payload.setdefault("sources", {})[key] = fields
    save_json(STATUS_FILE, payload)


def load_source_status() -> dict:
    """Read the run's status file. Missing file is not an error."""
    if not STATUS_FILE.exists():
        return {"sources": {}}
    try:
        payload = load_json(STATUS_FILE)
    except Exception:
        return {"sources": {}}
    payload.setdefault("sources", {})
    return payload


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
