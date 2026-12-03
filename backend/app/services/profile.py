import math

import numpy as np

QUICK_SKIP_S = 1.5
FULL_READ_S = 20.0

KIND_REWARD = {
    "open_abs": 1.0,
    "open_pdf": 1.5,
    "like": 1.5,
    "save": 2.0,
    "unlike": -1.0,
    "unsave": -1.0,
}


def reward(kind: str, dwell_ms: int | None) -> float:
    if kind == "dwell":
        seconds = (dwell_ms or 0) / 1000.0
        if seconds < QUICK_SKIP_S:
            return -0.4
        return min(1.0, math.log1p(seconds - QUICK_SKIP_S) / math.log1p(FULL_READ_S))
    return KIND_REWARD.get(kind, 0.0)


def learning_rate(event_count: int) -> float:
    return 0.05 + 0.25 / (1.0 + event_count / 50.0)


def update_vector(current: np.ndarray | None, paper_emb: np.ndarray, r: float, event_count: int) -> np.ndarray | None:
    if r == 0.0:
        return current
    if current is None:
        return paper_emb.astype(np.float32) if r > 0 else None
    eta = learning_rate(event_count)
    v = (1.0 - eta) * current + eta * r * paper_emb
    n = float(np.linalg.norm(v))
    return (v / n).astype(np.float32) if n > 0 else current


def update_affinity(affinity: dict[str, float], category: str, r: float) -> dict[str, float]:
    if r == 0.0:
        return affinity
    out = dict(affinity)
    out[category] = max(-1.0, min(1.0, 0.9 * out.get(category, 0.0) + 0.1 * r))
    return out
