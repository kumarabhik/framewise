"""Offline evaluation of explicit-feedback re-ranking (A/B arm B, `feedback.session_rank`) with SIMULATED clicks.

Everything here is SIMULATED: no real shopper clicked anything. Each simulated shopper gets a hidden, seeded
"taste" (one value per style attribute, drawn from what is in stock in their band). They react to the 10 frames
shown to them: more clicks/likes on frames that match the taste, dislikes on frames that match nothing.
We then measure how the separate session-ranking view moves away from the official list and towards the
simulated taste. A taste-blind control (same number of events on random shown frames) shows how much of the
movement comes from the signal rather than from re-scoring itself.

What this can say: whether the session view responds to feedback in the intended direction, how far it drifts
from the official list for each bounded session weight, and that it stays eligible and verified.
What it cannot say: anything about real-world uplift. The click model is an authored assumption.

The official Engine A list (`GlobalPopularity`, what `recommend_frames` serves) is computed once and never
reads feedback. tests/test_feedback_eval.py checks that recommend_frames is byte-identical before and after
feedback events.

  python -m framewise.evals.feedback_eval --data-dir data/synthetic --config config/fixture.yaml [--n 300]
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import numpy as np

from framewise.config import Config, load_config
from framewise.data.adapter import Dataset, load_dataset
from framewise.feedback import ATTRS, SESSION_WEIGHTS, session_rank
from framewise.rank.personalized import PersonalizedRanker
from framewise.rank.popularity import GlobalPopularity
from framewise.verify.rank import CatalogSnapshot, verify_top10

LABEL = "SIMULATED"
MAX_SESSION_WEIGHT = 0.5          # bound: feedback may never outweigh popularity + history together
WEIGHT_GRID = (0.0, 0.05, 0.15, 0.30, 0.50)
# authored click model (assumption, not fitted): probabilities given m = share of the 4 attributes matching taste
CLICK_BASE, CLICK_SLOPE = 0.10, 0.50
LIKE_P, LIKE_MIN_MATCH = 0.40, 0.75
DISLIKE_P, DISLIKE_MAX_MATCH = 0.30, 0.25


def check_weights(w: dict[str, float]) -> dict[str, float]:
    """Bounded, explicit weights: each in [0, 1], session <= MAX_SESSION_WEIGHT, sum > 0."""
    for k, v in w.items():
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not (0.0 <= float(v) <= 1.0) or v != v:
            raise ValueError(f"weight {k}={v!r} must be a number in [0, 1]")
    if w.get("session", 0.0) > MAX_SESSION_WEIGHT:
        raise ValueError(f"session weight {w['session']} exceeds the bound {MAX_SESSION_WEIGHT}")
    if sum(w.values()) <= 0:
        raise ValueError("weights sum to 0")
    return dict(w)


def weights_for(session_w: float) -> dict[str, float]:
    """Keep pop:history at the shipped 60:25 ratio; give `session_w` to feedback."""
    rest = 1.0 - session_w
    base = SESSION_WEIGHTS["pop"] + SESSION_WEIGHTS["history"]
    return check_weights({"pop": rest * SESSION_WEIGHTS["pop"] / base,
                          "history": rest * SESSION_WEIGHTS["history"] / base, "session": session_w})


@contextlib.contextmanager
def _live_feedback_on():
    old = os.environ.get("ENABLE_LIVE_FEEDBACK")
    os.environ["ENABLE_LIVE_FEEDBACK"] = "1"
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("ENABLE_LIVE_FEEDBACK", None)
        else:
            os.environ["ENABLE_LIVE_FEEDBACK"] = old


def _rng(seed: int, shopper_id: str, salt: str) -> np.random.Generator:
    h = int(hashlib.sha256(f"{seed}|{shopper_id}|{salt}".encode()).hexdigest()[:16], 16)
    return np.random.default_rng(h)


def match(frame: dict[str, Any], taste: dict[str, str]) -> float:
    return sum(frame.get(a) == v for a, v in taste.items()) / len(ATTRS)


def simulate_taste(pool_attrs: list[dict[str, Any]], rng: np.random.Generator) -> dict[str, str]:
    taste = {}
    for a in ATTRS:
        vals = sorted({f[a] for f in pool_attrs if isinstance(f.get(a), str)})
        if vals:
            taste[a] = vals[int(rng.integers(len(vals)))]
    return taste


def simulate_events(shown: list[str], attrs_of: dict, taste: dict, rng: np.random.Generator) -> list[tuple[str, str]]:
    ev = []
    for f in shown:
        m = match(attrs_of[f], taste)
        if rng.random() < CLICK_BASE + CLICK_SLOPE * m:
            ev.append(("click", f))
        if m >= LIKE_MIN_MATCH and rng.random() < LIKE_P:
            ev.append(("like", f))
        if m <= DISLIKE_MAX_MATCH and rng.random() < DISLIKE_P:
            ev.append(("dislike", f))
    return ev


def taste_blind(events: list[tuple[str, str]], shown: list[str], rng: np.random.Generator) -> list[tuple[str, str]]:
    """Control: same event types and count, frames chosen uniformly from the shown list (no taste signal)."""
    return [(e, shown[int(rng.integers(len(shown)))]) for e, _ in events]


def _boot_ci(x: np.ndarray, seed: int, b: int = 2000) -> list[float]:
    if len(x) == 0:
        return [float("nan")] * 2
    r = np.random.default_rng(seed)
    means = x[r.integers(0, len(x), size=(b, len(x)))].mean(axis=1)
    return [round(float(np.percentile(means, 2.5)), 4), round(float(np.percentile(means, 97.5)), 4)]


def evaluate(ds: Dataset, cfg: Config, n: int = 300, seed: int = 20261220,
             grid: tuple[float, ...] = WEIGHT_GRID) -> dict[str, Any]:
    t0 = time.perf_counter()
    for w in grid:
        weights_for(w)                                  # bounds checked before any work
    hist = ds.history_before("validation")              # past only: train split; validation labels never read
    official = GlobalPopularity(ds.catalog, cfg).fit(hist, ds.shoppers)
    chal = PersonalizedRanker(ds.catalog, cfg).fit(hist, ds.shoppers)
    snap = CatalogSnapshot.from_dataframe(ds.catalog)
    attrs_of = ds.catalog.set_index("frame_id")[list(ATTRS)].to_dict("index")
    k = cfg.scoring.top_k
    shoppers = sorted({s for s in ds.split_purchases("validation")["shopper_id"] if ds.shopper_band(s)})[:n]

    rows = []
    with _live_feedback_on():
        for sid in shoppers:
            band = ds.shopper_band(sid)
            off = official.rank(band, "x", None).frame_ids
            if len(off) < k:
                continue
            pool = [str(x) for x in official.ids[official.eligible_mask(band, None)]]
            rng = _rng(seed, sid, "taste")
            taste = simulate_taste([attrs_of[f] for f in pool], rng)
            shown, _, _ = session_rank(chal, sid, band, None, [], attrs_of, top_k=k, weights=weights_for(0.0))
            ev = simulate_events(shown, attrs_of, taste, _rng(seed, sid, "events"))
            ctrl = taste_blind(ev, shown, _rng(seed, sid, "control"))
            r = {"shopper_id": sid, "n_events": len(ev), "official_match": float(np.mean([match(attrs_of[f], taste) for f in off]))}
            for w in grid:
                for kind, events in (("sim", ev), ("ctrl", ctrl)):
                    ids, _, _ = session_rank(chal, sid, band, None, events, attrs_of, top_k=k, weights=weights_for(w))
                    chk = verify_top10(ids, band, None, snap, top_k=k)
                    r[(kind, w)] = {
                        "match": float(np.mean([match(attrs_of[f], taste) for f in ids])),
                        "strong": float(np.mean([match(attrs_of[f], taste) >= LIKE_MIN_MATCH for f in ids])),
                        "overlap_official": len(set(ids) & set(off)) / k,
                        "overlap_shown": len(set(ids) & set(shown)) / k,
                        "verified": bool(chk.passed), "eligible": set(ids) <= set(pool),
                        "distinct": len(ids) == len(set(ids)),
                    }
            rows.append(r)

    def agg(kind: str, w: float) -> dict[str, Any]:
        cells = [r[(kind, w)] for r in rows]
        m = np.array([c["match"] for c in cells])
        m0 = np.array([r[(kind, 0.0)]["match"] for r in rows])
        d = m - m0
        return {"taste_match_at10": round(float(m.mean()), 4),
                "strong_match_share": round(float(np.mean([c["strong"] for c in cells])), 4),
                "delta_vs_no_feedback": round(float(d.mean()), 4), "delta_ci95": _boot_ci(d, seed),
                "overlap_with_official": round(float(np.mean([c["overlap_official"] for c in cells])), 4),
                "overlap_with_shown": round(float(np.mean([c["overlap_shown"] for c in cells])), 4),
                "verifier_pass_rate": round(float(np.mean([c["verified"] for c in cells])), 4),
                "all_eligible": all(c["eligible"] for c in cells), "all_distinct": all(c["distinct"] for c in cells)}

    return {
        "label": LABEL, "note": "Simulated clicks from an authored click model; no real-world uplift is claimed.",
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "dataset": {"mode": cfg.dataset_mode, "sha256": ds.manifest["dataset_sha256"], "history": "train split only"},
        "seed": seed, "n_shoppers": len(rows),
        "mean_events_per_shopper": round(float(np.mean([r["n_events"] for r in rows])), 2) if rows else 0.0,
        "click_model": {"click_p": f"{CLICK_BASE} + {CLICK_SLOPE} * match", "like_p": f"{LIKE_P} if match >= {LIKE_MIN_MATCH}",
                        "dislike_p": f"{DISLIKE_P} if match <= {DISLIKE_MAX_MATCH}"},
        "weights": {str(w): weights_for(w) for w in grid}, "session_weight_bound": MAX_SESSION_WEIGHT,
        "official_taste_match_at10": round(float(np.mean([r["official_match"] for r in rows])), 4) if rows else None,
        "simulated": {str(w): agg("sim", w) for w in grid},
        "taste_blind_control": {str(w): agg("ctrl", w) for w in grid},
        "runtime_s": round(time.perf_counter() - t0, 2),
    }


def to_markdown(res: dict[str, Any]) -> str:
    L = [f"# Feedback re-rank, offline ({res['label']})", "", res["note"], "",
         f"- dataset {res['dataset']['mode']} sha {res['dataset']['sha256']}, history = {res['dataset']['history']}; "
         f"seed {res['seed']}; n = {res['n_shoppers']} shoppers; {res['mean_events_per_shopper']} events/shopper",
         f"- official list taste-match@10: {res['official_taste_match_at10']}", "",
         "| session weight | taste-match@10 | Δ vs w=0 [95% CI] | strong-match share | overlap w/ official | verifier | control Δ [95% CI] |",
         "|---|---|---|---|---|---|---|"]
    for w, a in res["simulated"].items():
        c = res["taste_blind_control"][w]
        L.append(f"| {w} | {a['taste_match_at10']} | {a['delta_vs_no_feedback']:+.4f} {a['delta_ci95']} | {a['strong_match_share']} | "
                 f"{a['overlap_with_official']} | {a['verifier_pass_rate']:.0%} | {c['delta_vs_no_feedback']:+.4f} {c['delta_ci95']} |")
    return "\n".join(L) + "\n"


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data-dir", default="data/synthetic")
    ap.add_argument("--config", default="config/fixture.yaml")
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--seed", type=int, default=20261220)
    ap.add_argument("--out-dir", default="artifacts/agent_b")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    res = evaluate(load_dataset(a.data_dir, cfg), cfg, n=a.n, seed=a.seed)
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (out / f"feedback_eval_{stamp}.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    md = to_markdown(res)
    (out / f"feedback_eval_{stamp}.md").write_text(md, encoding="utf-8")
    sys.stdout.buffer.write(md.encode("utf-8")); sys.stdout.flush()
    print(f"saved {out / f'feedback_eval_{stamp}.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
