"""Stage 9: predict.

Input:  data/processed/aligned_daily.csv
Output: reports/prediction.json

Task: predict whether a ticker closes up or down on the next trading session,
using only sentiment features known at the close of the current session.

Model: logistic regression, written here with numpy rather than pulled from
scikit-learn, so the mechanics are visible and the dependency list stays short.
Swapping in sklearn.linear_model.LogisticRegression is a few lines if you
prefer; the features and the split are the same.

Two rules that make the number mean something:
  1. Time-based split. Train on the earlier sessions, test on the later ones,
     never shuffled. Shuffling rows that sit one day apart leaks the answer.
  2. Scaling is fitted on the training rows only, then applied to the test rows.
     Fitting it on everything would leak again.

Reported against a naive baseline: always predict the most common direction seen
in training. If the model cannot beat that, the honest line is that sentiment
did not add predictive value on this sample, and this file says so.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

from . import utils
from .utils import PipelineError, log

OUTPUT = utils.REPORTS / "prediction.json"
FEATURES = [
    "mean_sentiment",
    "log_mentions",
    "sentiment_weighted",
    "net_label_ratio",
    "ret_1d",
]


def _sigmoid(z):
    import numpy as np

    return 1.0 / (1.0 + np.exp(-np.clip(z, -500, 500)))


def _fit(X, y, lr: float, iterations: int, l2: float):
    import numpy as np

    n, d = X.shape
    w = np.zeros(d)
    b = 0.0
    for _ in range(iterations):
        p = _sigmoid(X @ w + b)
        error = p - y
        grad_w = (X.T @ error) / n + l2 * w
        grad_b = error.mean()
        w -= lr * grad_w
        b -= lr * grad_b
    return w, b


def _predict(X, w, b):
    import numpy as np

    return (_sigmoid(X @ w + b) >= 0.5).astype(int)


def run(cfg: dict) -> dict:
    import numpy as np
    import pandas as pd

    frame = pd.read_csv(utils.DATA_PROCESSED / "aligned_daily.csv")
    frame["date"] = pd.to_datetime(frame["date"])
    frame = frame[frame["next_up"] >= 0].copy()
    if frame.empty:
        raise PipelineError(
            "No rows with a next-day outcome. The window is too short, or the\n"
            "  price file does not extend past the last post date."
        )

    frame["log_mentions"] = np.log1p(frame["mentions"])
    frame["net_label_ratio"] = frame["pos_ratio"] - frame["neg_ratio"]

    pcfg = cfg.get("prediction", {})
    train_fraction = float(pcfg.get("train_fraction", 0.7))
    lr = float(pcfg.get("learning_rate", 0.35))
    iterations = int(pcfg.get("iterations", 4000))
    l2 = float(pcfg.get("l2", 0.01))

    # --- time-based split, by date so no day straddles the boundary --------
    dates = sorted(frame["date"].unique())
    cut = max(1, min(len(dates) - 1, int(round(len(dates) * train_fraction))))
    train_dates, test_dates = dates[:cut], dates[cut:]
    train = frame[frame["date"].isin(train_dates)]
    test = frame[frame["date"].isin(test_dates)]

    if len(train) < 10 or len(test) < 5:
        log("  ! not enough rows for a meaningful split; reporting anyway")

    X_train = train[FEATURES].to_numpy(dtype=float)
    y_train = train["next_up"].to_numpy(dtype=int)
    X_test = test[FEATURES].to_numpy(dtype=float)
    y_test = test["next_up"].to_numpy(dtype=int)

    # --- standardise using training statistics only -----------------------
    mean = X_train.mean(axis=0)
    std = X_train.std(axis=0)
    std[std == 0] = 1.0
    X_train_s = (X_train - mean) / std
    X_test_s = (X_test - mean) / std

    w, b = _fit(X_train_s, y_train, lr, iterations, l2)
    pred_train = _predict(X_train_s, w, b)
    pred_test = _predict(X_test_s, w, b)

    def accuracy(pred, truth) -> float:
        return float((pred == truth).mean()) if len(truth) else float("nan")

    model_acc = accuracy(pred_test, y_test)

    # --- naive baselines ---------------------------------------------------
    majority = int(np.bincount(y_train, minlength=2).argmax()) if len(y_train) else 1
    naive_acc = float((y_test == majority).mean()) if len(y_test) else float("nan")
    up_rate_test = float(y_test.mean()) if len(y_test) else float("nan")

    # confusion matrix for the positive ("up") class
    tp = int(((pred_test == 1) & (y_test == 1)).sum())
    fp = int(((pred_test == 1) & (y_test == 0)).sum())
    tn = int(((pred_test == 0) & (y_test == 0)).sum())
    fn = int(((pred_test == 0) & (y_test == 1)).sum())
    precision = tp / (tp + fp) if (tp + fp) else float("nan")
    recall = tp / (tp + fn) if (tp + fn) else float("nan")

    diff = model_acc - naive_acc
    if math.isnan(diff):
        verdict = "inconclusive: not enough test rows"
    elif diff > 0.02:
        verdict = "model beat the naive baseline"
    elif diff < -0.02:
        verdict = "model did NOT beat the naive baseline"
    else:
        verdict = "model tied with the naive baseline"

    if cfg["mode"] == "sample" and not math.isnan(diff):
        verdict = verdict + " (on synthetic sample data, so this is not evidence of skill)"

    warnings = []
    if len(test) < 30:
        warnings.append(
            f"only {len(test)} test rows: one extra correct call moves accuracy by "
            f"{100/len(test):.1f} points, so treat this as a smoke test, not a result"
        )
    if cfg["mode"] == "sample":
        warnings.append(
            "this run used bundled sample data; the sample sentiment was generated "
            "independently of price moves on purpose, so near-50% accuracy here is "
            "the expected answer and says nothing about the method"
        )

    coefs = {name: round(float(c), 4) for name, c in zip(FEATURES, w)}

    payload = {
        "task": "predict next-session direction (up=1) from same-session sentiment features",
        "features": FEATURES,
        "model": "logistic regression (numpy, L2)",
        "split": {
            "type": "time-based, no shuffle",
            "train_rows": int(len(train)),
            "test_rows": int(len(test)),
            "train_dates": [str(d.date()) for d in train_dates],
            "test_dates": [str(d.date()) for d in test_dates],
        },
        "results": {
            "model_accuracy": round(model_acc, 4),
            "naive_baseline_accuracy": round(naive_acc, 4),
            "naive_baseline_rule": f"always predict {'up' if majority == 1 else 'down'}",
            "difference": round(diff, 4) if not math.isnan(diff) else None,
            "train_accuracy": round(accuracy(pred_train, y_train), 4),
            "test_up_rate": round(up_rate_test, 4) if not math.isnan(up_rate_test) else None,
            "precision_up": round(precision, 4) if not math.isnan(precision) else None,
            "recall_up": round(recall, 4) if not math.isnan(recall) else None,
            "confusion": {"tp": tp, "fp": fp, "tn": tn, "fn": fn},
        },
        "coefficients_standardised": coefs,
        "verdict": verdict,
        "warnings": warnings,
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "mode": cfg["mode"],
    }
    utils.save_json(OUTPUT, payload)

    # --- console report ----------------------------------------------------
    log(f"    features      : {', '.join(FEATURES)}")
    log(f"    train         : {len(train)} rows, {train_dates[0].date()} to {train_dates[-1].date()}")
    log(f"    test          : {len(test)} rows, {test_dates[0].date()} to {test_dates[-1].date()}")
    label_model = "logistic regression (test)"
    label_naive = f"naive: always {('up' if majority else 'down')}"
    width = 31
    rule = "+" + "-" * width + "+----------+"
    log("")
    log("    " + rule)
    log(f"    |{'model / baseline':<{width}}| accuracy |")
    log("    " + rule)
    log(f"    |{label_model:<{width}}|  {model_acc*100:5.1f}%  |")
    log(f"    |{label_naive:<{width}}|  {naive_acc*100:5.1f}%  |")
    log("    " + rule)
    log(f"    difference     : {diff*100:+.1f} points")
    log(f"    verdict        : {verdict}")
    log(f"    up rate in test: {up_rate_test*100:.1f}%")
    for warning in warnings:
        log(f"    ! {warning}")
    return {"verdict": verdict, "model_accuracy": model_acc,
            "naive_accuracy": naive_acc, "output": utils.rel(OUTPUT)}
