"""L1: in-session pairwise preference learner (design §5 R2). Session view (A/B arm B) ONLY.

Pairwise logistic with a diagonal precision (one Newton-style step per comparison, neutral prior):

    d = x(winner) - x(loser)
    p = sigmoid(theta . d)
    h += p (1 - p) d^2                 (diagonal precision, starts at PRIOR_PRECISION)
    theta += eta (1 - p) d / h         (y = 1 because d is always oriented winner - loser)
    theta = clip(theta, -3, 3)

Session score of a frame: sigmoid(theta . x) in (0, 1); 0.5 = neutral (theta = 0 => no reordering at all).

Choices: `prefer(w, l)` is one vote. `both(a, b)` is recorded but is NOT a vote. `neither(a, b)` dismisses both
frames from THIS session's view only (no vote, nothing persisted beyond the session). `undo()` drops the last
choice and replays the retained choices from the neutral prior, so state is always a pure function of the
retained log. Nothing here touches the official Engine A list, eligibility or the verifier.
"""
from __future__ import annotations

from typing import Iterable, Optional

import numpy as np

from framewise.learning.features import FrameEncoder

ETA, CLIP, PRIOR_PRECISION = 0.5, 3.0, 1.0
CHOICES = ("prefer", "both", "neither")
STRENGTH = {"like": 2, "shortlist": 2, "click": 1}


def _sigmoid(z):
    return 1.0 / (1.0 + np.exp(-z))


class PairwiseLearner:
    def __init__(self, enc: FrameEncoder, eta: float = ETA, clip: float = CLIP, prior_precision: float = PRIOR_PRECISION):
        if not (0 < eta <= 1) or clip <= 0 or prior_precision <= 0:
            raise ValueError("eta in (0,1], clip > 0, prior_precision > 0")
        self.enc, self.eta, self.clip, self.h0 = enc, eta, clip, prior_precision
        self.log: list[tuple[str, str, str]] = []
        self._reset()

    def _reset(self) -> None:
        k = len(self.enc.names)
        self.theta, self.h = np.zeros(k), np.full(k, self.h0)
        self.dismissed: set[str] = set()
        self.votes = 0

    def _apply(self, kind: str, a: str, b: str) -> None:
        if kind == "prefer":
            d = self.enc.x(a) - self.enc.x(b)
            if not d.any():
                return                                   # identical features: no information
            p = float(_sigmoid(self.theta @ d))
            self.h = self.h + p * (1 - p) * d * d
            self.theta = np.clip(self.theta + self.eta * (1 - p) * d / self.h, -self.clip, self.clip)
            self.votes += 1
        elif kind == "neither":
            self.dismissed |= {a, b}
        # "both": recorded, deliberately no update

    def choose(self, kind: str, a: str, b: str) -> None:
        if kind not in CHOICES:
            raise ValueError(f"unknown choice {kind!r}; expected one of {CHOICES}")
        if a == b:
            raise ValueError("a pairwise choice needs two different frames")
        self.log.append((kind, str(a), str(b)))
        self._apply(kind, str(a), str(b))

    def prefer(self, winner: str, loser: str) -> None:
        self.choose("prefer", winner, loser)

    def both(self, a: str, b: str) -> None:
        self.choose("both", a, b)

    def neither(self, a: str, b: str) -> None:
        self.choose("neither", a, b)

    def undo(self) -> Optional[tuple[str, str, str]]:
        if not self.log:
            return None
        last = self.log.pop()
        self.replay()
        return last

    def replay(self) -> None:
        self._reset()
        for k, a, b in self.log:
            self._apply(k, a, b)

    def fit_pairs(self, pairs: Iterable[tuple[str, str]]) -> "PairwiseLearner":
        for w, l in pairs:
            self.prefer(w, l)
        return self

    def scores(self, frame_ids: list[str]) -> list[float]:
        return [float(v) for v in _sigmoid(self.enc.matrix(frame_ids) @ self.theta)]

    def explain(self, top: int = 4):
        return self.enc.explain(self.theta, top)


class WinnerMinusLoser:
    """Baseline: theta = sum over votes of (x_w - x_l); score rescaled to [0,1] with 0.5 neutral."""

    def __init__(self, enc: FrameEncoder):
        self.enc, self.theta = enc, np.zeros(len(enc.names))

    def fit_pairs(self, pairs: Iterable[tuple[str, str]]) -> "WinnerMinusLoser":
        for w, l in pairs:
            self.theta = self.theta + self.enc.x(w) - self.enc.x(l)
        return self

    def scores(self, frame_ids: list[str]) -> list[float]:
        s = self.enc.matrix(frame_ids) @ self.theta
        m = float(np.max(np.abs(s))) if len(s) else 0.0
        return [0.5] * len(s) if m == 0 else [float(v) for v in (s / m + 1) / 2]


def pairs_from_events(events: Iterable[tuple[str, str]], shown: list[str]) -> list[tuple[str, str]]:
    """Explicit comparisons only, among frames shown in this session (unobserved != disliked):
    any positive (click/like/shortlist) beats any disliked frame, and a like/shortlist beats a click-only frame.
    A dislike overrides a positive on the same frame. Deterministic order (shown order)."""
    shown_set = set(shown)
    pos: dict[str, int] = {}
    neg: set[str] = set()
    for ev, f in events:
        if f not in shown_set:
            continue
        if ev == "dislike":
            neg.add(f)
        elif ev in STRENGTH:
            pos[f] = max(pos.get(f, 0), STRENGTH[ev])
    for f in neg:
        pos.pop(f, None)
    order = {f: i for i, f in enumerate(shown)}
    P = sorted(pos, key=order.get)
    N = sorted(neg, key=order.get)
    pairs = [(w, l) for w in P for l in N]
    pairs += [(w, l) for w in P if pos[w] == 2 for l in P if pos[l] == 1]
    return pairs
