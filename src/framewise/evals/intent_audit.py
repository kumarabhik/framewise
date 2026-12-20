"""LANE B N4: independent leakage and robustness audit of intent_popularity (LANE A's Track 2 champion).

Checks (all lists go through the same code path the tournament uses):
1. event scramble  - delete, permute or inject events at/after the split start; lists must be byte-identical
2. label scramble  - permute the frame_id of validation+test purchase rows; lists must be byte-identical
3. cutoff edge     - an add_to_cart on every listed shopper's top non-listed in-band frame, stamped EXACTLY at
                     the cutoff, must change nothing
4. leak probe      - where the validation gain comes from: time from the last pre-cutoff browse of the target to
                     the cutoff and to the order, gain by days-after-cutoff, and an embargo ablation
5. robustness      - gamma and half-life off the frozen point (report only, never a re-selection)
6. mutation        - the same checks run against a model class with the cutoff filter removed must fail
7. fairness        - browsed vs not-browsed, and not-browsed lists identical to the champion's

Test split: lists only. No test hit, no test label read (label scramble permutes test rows blindly; event
injection on the test split uses seeded random in-band frames, not test targets). Hit metrics: validation only.
Output carries aggregates only: no shopper ids, no frame ids.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

import numpy as np
import pandas as pd

from framewise.evals.stats import clustered_bootstrap
from framewise.rank.intent import IntentPopularity
from framewise.rank.popularity import GlobalPopularity

HOUR = pd.Timedelta(hours=1)
CUTOFF_BINS_H = [1, 6, 24, 72, 168, 720, 2160]          # 1 h, 6 h, 1 d, 3 d, 7 d, 30 d, 90 d
AFTER_BINS_D = [1, 3, 7, 14, 21, 28]
EMBARGO_H = [0, 1, 24, 168, 720]
GRID = [("frozen", 10.0, 60.0), ("gamma_3", 3.0, 60.0), ("gamma_30", 30.0, 60.0),
        ("half_life_14", 10.0, 14.0), ("half_life_120", 10.0, 120.0), ("history_first_gamma_1000", 1000.0, 60.0)]


# ---------- list building ----------

def fit_intent(ds, cfg, split: str, interactions: Optional[pd.DataFrame], cls=IntentPopularity,
               hist: Optional[pd.DataFrame] = None, **kw) -> IntentPopularity:
    h = ds.history_before(split) if hist is None else hist
    return cls(ds.catalog, cfg, **kw).fit(h, ds.shoppers, interactions, ds.split_start(split))


def unbanded(cfg) -> bool:
    return cfg.size_policy.shopper_band_source == "declared_live"


def intent_lists(model, ds, cfg, shoppers: Iterable[str]) -> list[tuple[str, ...]]:
    unb = unbanded(cfg)
    return [tuple(model.rank_for(s, ds.shopper_band(s), None, allow_unbanded=unb).frame_ids) for s in shoppers]


def champion_lists(model, ds, cfg, shoppers: Iterable[str]) -> list[tuple[str, ...]]:
    unb = unbanded(cfg)
    return [tuple(model.rank(ds.shopper_band(s), ds.shopper_rx_group(s), None, allow_unbanded=unb).frame_ids)
            for s in shoppers]


def digest(shoppers: list[str], lists: list[tuple[str, ...]]) -> str:
    h = hashlib.sha256()
    for s, l in zip(shoppers, lists):
        h.update(f"{s}\t{','.join(l)}\n".encode())
    return h.hexdigest()


def compare(shoppers, base, other) -> dict[str, Any]:
    diff = sum(a != b for a, b in zip(base, other))
    return {"rows": len(base), "rows_changed": int(diff), "byte_identical": digest(shoppers, base) == digest(shoppers, other)}


# ---------- 1/3 event scramble ----------

def scramble_variants(ev: pd.DataFrame, cutoff: pd.Timestamp, ds, cfg, shoppers: list[str],
                      targets: Optional[pd.DataFrame], seed: int) -> Iterable[tuple[str, pd.DataFrame]]:
    """Event logs that differ from `ev` ONLY at ts >= cutoff. `targets` (shopper_id, frame_id, purchased_at) are
    injected when given (validation); otherwise seeded random in-band frames are injected (test: labels unread).
    Yields one log at a time so only one scrambled copy of the event table is in memory."""
    rng = np.random.default_rng(seed)
    past_m = (ev["ts"] < cutoff).to_numpy()
    yield "delete_future", ev[past_m]
    perm = ev[~past_m].copy()
    for c in ("shopper_id", "frame_id", "event_type"):
        perm[c] = perm[c].to_numpy()[rng.permutation(len(perm))]
    perm["ts"] = cutoff + pd.to_timedelta(rng.integers(0, 30 * 86400, len(perm)), unit="s")
    both = pd.concat([ev[past_m], perm], ignore_index=True)
    del perm
    yield "permute_future", both
    del both
    cat = ds.catalog
    if targets is not None:
        inj = pd.DataFrame({"shopper_id": targets["shopper_id"].astype(str).to_numpy(),
                            "frame_id": targets["frame_id"].astype(str).to_numpy()})
        times = [cutoff] * len(inj) + list(pd.to_datetime(targets["purchased_at"], utc=True) - pd.Timedelta(seconds=1))
        inj = pd.concat([inj, inj], ignore_index=True)
    else:
        by_band = {b: g["frame_id"].astype(str).to_numpy() for b, g in cat.groupby("size_band")}
        allf = cat["frame_id"].astype(str).to_numpy()
        pick = [(s, rng.choice(by_band.get(ds.shopper_band(s), allf))) for s in shoppers]
        inj = pd.DataFrame(pick + pick, columns=["shopper_id", "frame_id"])
        times = [cutoff] * len(pick) + list(cutoff + pd.to_timedelta(rng.integers(1, 30 * 86400, len(pick)), unit="s"))
    inj["event_type"] = "add_to_cart"
    inj["ts"] = pd.to_datetime(pd.Series(times), utc=True).to_numpy()
    inj["ts"] = pd.to_datetime(inj["ts"], utc=True)
    yield "inject_carts_at_and_after_cutoff", pd.concat([ev, inj[ev.columns]], ignore_index=True)


def at_cutoff_variant(ev: pd.DataFrame, cutoff: pd.Timestamp, model, ds, shoppers: list[str],
                      shift: pd.Timedelta = pd.Timedelta(0)) -> tuple[pd.DataFrame, int]:
    """3. An add_to_cart stamped exactly at the cutoff on each shopper's best NON-listed in-band frame: if `<` were
    `<=`, that frame (weight 5) would enter the list for most shoppers."""
    rows = []
    for s in shoppers:
        sc = model.scores_for(s)
        m = model.eligible_mask(ds.shopper_band(s), None, unbanded(model.cfg))
        cand = np.flatnonzero(m)
        if len(cand) <= model.cfg.scoring.top_k:
            continue
        order = cand[np.argsort(-sc[cand], kind="stable")]
        rows.append((s, str(model.ids[order[model.cfg.scoring.top_k]]), "add_to_cart", cutoff - shift))
    inj = pd.DataFrame(rows, columns=["shopper_id", "frame_id", "event_type", "ts"])
    inj["ts"] = pd.to_datetime(inj["ts"], utc=True)
    return pd.concat([ev, inj[ev.columns]], ignore_index=True), len(inj)


def event_scramble(ds, cfg, split: str, shoppers: list[str], targets: Optional[pd.DataFrame], cls=IntentPopularity,
                   seed: int = 20261220) -> dict[str, Any]:
    ev = ds.interactions
    cutoff = ds.split_start(split)
    hist = ds.history_before(split)
    base_model = fit_intent(ds, cfg, split, ev, cls, hist)
    base = intent_lists(base_model, ds, cfg, shoppers)
    res = {"cutoff": str(cutoff), "events_at_or_after_cutoff": int((ev["ts"] >= cutoff).sum()),
           "base_digest": digest(shoppers, base), "variants": {}}
    for name, ev2 in scramble_variants(ev, cutoff, ds, cfg, shoppers, targets, seed):
        m = fit_intent(ds, cfg, split, ev2, cls, hist)
        del ev2
        res["variants"][name] = compare(shoppers, base, intent_lists(m, ds, cfg, shoppers))
        del m
    ev3, n_inj = at_cutoff_variant(ev, cutoff, base_model, ds, shoppers)
    m = fit_intent(ds, cfg, split, ev3, cls, hist)
    res["variants"]["cart_exactly_at_cutoff"] = {**compare(shoppers, base, intent_lists(m, ds, cfg, shoppers)),
                                                 "events_injected": n_inj}
    # positive control: the same cart 1 s BEFORE the cutoff must change lists, or check 3 has no power
    ev4, _ = at_cutoff_variant(ev, cutoff, base_model, ds, shoppers, pd.Timedelta(seconds=1))
    m = fit_intent(ds, cfg, split, ev4, cls, hist)
    pc = compare(shoppers, base, intent_lists(m, ds, cfg, shoppers))
    res["positive_control_cart_1s_before_cutoff"] = {**pc, "has_power": pc["rows_changed"] > 0}
    res["passed"] = all(v["byte_identical"] for v in res["variants"].values()) and pc["rows_changed"] > 0
    return res


# ---------- 2 label scramble ----------

def label_scramble(ds, cfg, split: str, shoppers: list[str], cls=IntentPopularity, seed: int = 20261220) -> dict[str, Any]:
    """Scramble frame_id on the purchase rows of `split` and every later split (blind: nothing is read from
    them). Earlier splits are legitimate history and stay put. The lists for `split` must not change.
    permute: shuffles labels among those rows (keeps every frame's count, so it only catches per-shopper use).
    resample: seeded random catalogue frames (changes counts, so it also catches a leak through popularity)."""
    rng = np.random.default_rng(seed)
    base = intent_lists(fit_intent(ds, cfg, split, ds.interactions, cls), ds, cfg, shoppers)
    later = ("validation", "test") if split == "validation" else ("test",)
    m = ds.purchases["split"].isin(later).to_numpy()
    ids = ds.catalog["frame_id"].astype(str).to_numpy()
    r: dict[str, Any] = {"rows": len(shoppers), "rows_permuted": int(m.sum()), "variants": {}}
    for name in ("permute", "resample"):
        p = ds.purchases.copy()
        new = p.loc[m, "frame_id"].to_numpy()[rng.permutation(int(m.sum()))] if name == "permute" \
            else rng.choice(ids, int(m.sum()))
        p.loc[m, "frame_id"] = new
        d2 = copy.copy(ds)
        d2.purchases = p
        r["variants"][name] = compare(shoppers, base, intent_lists(fit_intent(d2, cfg, split, ds.interactions, cls),
                                                                     d2, cfg, shoppers))
    r["rows_changed"] = max(v["rows_changed"] for v in r["variants"].values())
    r["byte_identical"] = all(v["byte_identical"] for v in r["variants"].values())
    r["passed"] = r["byte_identical"]
    return r


# ---------- 4 leak probe, 7 fairness (validation only) ----------

def _bins(values_h: np.ndarray, edges_h: list[float], unit: str) -> dict[str, int]:
    out, lo = {}, 0.0
    for e in edges_h:
        out[f"<={e / 24:g}d" if unit == "d" else f"<={e:g}h"] = int(((values_h > lo) & (values_h <= e)).sum()) \
            if lo else int((values_h <= e).sum())
        lo = e
    out[f">{edges_h[-1] / 24:g}d" if unit == "d" else f">{edges_h[-1]:g}h"] = int((values_h > edges_h[-1]).sum())
    return out


def _q(x: np.ndarray) -> Optional[dict[str, float]]:
    if len(x) == 0:
        return None
    return {k: round(float(np.percentile(x, p)), 2) for k, p in (("p5", 5), ("p25", 25), ("p50", 50), ("p75", 75), ("p95", 95))}


def last_browse(ev: pd.DataFrame, q: pd.DataFrame, before: pd.Series) -> pd.Series:
    """Latest intent event by the same shopper on the same frame with ts < before (per row of q)."""
    key = pd.DataFrame({"shopper_id": q["shopper_id"].astype(str).to_numpy(), "frame_id": q["frame_id"].astype(str).to_numpy(),
                        "before": pd.to_datetime(before, utc=True).to_numpy(), "row": np.arange(len(q))})
    keep = ev["shopper_id"].astype(str).isin(set(key["shopper_id"])).to_numpy() if not ev["shopper_id"].dtype == "category" \
        else ev["shopper_id"].isin(set(key["shopper_id"])).to_numpy()
    e = ev.loc[keep, ["shopper_id", "frame_id", "ts"]].copy()
    e["shopper_id"], e["frame_id"] = e["shopper_id"].astype(str), e["frame_id"].astype(str)
    j = key.merge(e, on=["shopper_id", "frame_id"], how="left")
    j = j[j["ts"] < j["before"]]
    last = j.groupby("row")["ts"].max()
    out = pd.Series(pd.NaT, index=range(len(q)), dtype="datetime64[ns, UTC]")
    out.loc[last.index] = last.to_numpy()
    return out


def leak_probe(ds, cfg, champ, chal, q: pd.DataFrame, cutoff: pd.Timestamp) -> dict[str, Any]:
    shoppers = q["shopper_id"].astype(str).tolist()
    tgt = q["frame_id"].astype(str).to_numpy()
    lc, li = champion_lists(champ, ds, cfg, shoppers), intent_lists(chal, ds, cfg, shoppers)
    hc = np.array([t in l for t, l in zip(tgt, lc)])
    hi = np.array([t in l for t, l in zip(tgt, li)])
    T = pd.to_datetime(q["purchased_at"], utc=True).reset_index(drop=True)
    L = last_browse(ds.interactions, q.reset_index(drop=True), pd.Series([cutoff] * len(q)))
    browsed_tgt = L.notna().to_numpy()
    gained, lost = hi & ~hc, hc & ~hi
    to_cut_h = ((cutoff - L).dt.total_seconds() / 3600).to_numpy()
    to_order_h = ((T - L).dt.total_seconds() / 3600).to_numpy()
    after_h = ((T - cutoff).dt.total_seconds() / 3600).to_numpy()
    # diagnostic only (never used to rank): the latest same-frame browse at ANY time before the order
    L_any = last_browse(ds.interactions, q.reset_index(drop=True), T)
    any_h = ((T - L_any).dt.total_seconds() / 3600).to_numpy()
    by_after = {}
    lo = 0
    for e in AFTER_BINS_D + [10 ** 6]:
        m = (after_h >= lo * 24) & (after_h < e * 24)
        lab = f"{lo}-{e}d" if e < 10 ** 6 else f">={lo}d"
        by_after[lab] = {"n": int(m.sum()), "champion": round(float(hc[m].mean()), 4) if m.any() else None,
                         "intent": round(float(hi[m].mean()), 4) if m.any() else None,
                         "target_browsed_before_cutoff": round(float(browsed_tgt[m].mean()), 4) if m.any() else None}
        lo = e
    return {
        "n": int(len(q)), "hits_champion": int(hc.sum()), "hits_intent": int(hi.sum()),
        "gained": int(gained.sum()), "lost": int(lost.sum()),
        "gained_with_target_browsed_before_cutoff": int((gained & browsed_tgt).sum()),
        "rows_with_target_browsed_before_cutoff": int(browsed_tgt.sum()),
        "intent_hit_rate_when_target_browsed": round(float(hi[browsed_tgt].mean()), 4) if browsed_tgt.any() else None,
        "gained_by_last_browse_to_cutoff": _bins(to_cut_h[gained & browsed_tgt], CUTOFF_BINS_H, "h"),
        "gained_within_N_hours_of_cutoff": {f"{n}h": int((gained & browsed_tgt & (to_cut_h <= n)).sum()) for n in (1, 6, 24, 72)},
        "last_browse_to_order_days_gained": _q(to_order_h[gained & browsed_tgt] / 24),
        "last_browse_to_cutoff_days_gained": _q(to_cut_h[gained & browsed_tgt] / 24),
        "order_after_cutoff_days_all": _q(after_h / 24),
        "by_days_after_cutoff": by_after,
        "diagnostic_any_browse_before_order": {
            "note": "uses events after the cutoff; describes the generator funnel, never used to rank",
            "share_with_same_frame_browse_ever": round(float(np.isfinite(any_h).mean()), 4),
            "share_within": {f"{n}h": round(float((any_h <= n).mean()), 4) for n in (1, 24, 168, 720)},
            "gap_days": _q(any_h[np.isfinite(any_h)] / 24)},
        "_hits": (hc, hi, lc, li),
    }


def embargo(ds, cfg, q, cutoff, champ_hits) -> dict[str, Any]:
    """Drop events in the N hours before the cutoff (ref time stays the cutoff); does the gain survive?"""
    shoppers = q["shopper_id"].astype(str).tolist()
    tgt = q["frame_id"].astype(str).to_numpy()
    hist = ds.history_before("validation")
    out = {}
    for n in EMBARGO_H:
        ev = ds.interactions[ds.interactions["ts"] < cutoff - n * HOUR]
        m = IntentPopularity(ds.catalog, cfg).fit(hist, ds.shoppers, ev, cutoff)
        hi = np.array([t in l for t, l in zip(tgt, intent_lists(m, ds, cfg, shoppers))])
        out[f"{n}h"] = {"hit_at_10": round(float(hi.mean()), 4), "delta_pp": round(100 * float(hi.mean() - champ_hits.mean()), 2)}
    return out


def robustness(ds, cfg, q, champ_hits, reps: int, seed: int) -> dict[str, Any]:
    shoppers = q["shopper_id"].astype(str).tolist()
    tgt = q["frame_id"].astype(str).to_numpy()
    hist = ds.history_before("validation")
    out = {}
    for name, g, hl in GRID:
        m = fit_intent(ds, cfg, "validation", ds.interactions, IntentPopularity, hist, gamma=g, half_life_days=hl)
        hi = np.array([t in l for t, l in zip(tgt, intent_lists(m, ds, cfg, shoppers))])
        b = clustered_bootstrap(champ_hits, hi, np.array(shoppers), reps=reps, seed=seed)
        out[name] = {"gamma": g, "half_life_days": hl, "hit_at_10": round(float(hi.mean()), 4),
                     "delta_pp": round(100 * b["delta"], 2), "ci95_pp": [round(100 * c, 2) for c in b["ci95"]]}
    return out


def fairness(chal, q, hc, hi, lc, li) -> dict[str, Any]:
    br = np.array([str(s) in chal.intent for s in q["shopper_id"]])
    same = np.array([a == b for a, b in zip(lc, li)])

    def rate(h, m):
        return round(float(h[m].mean()), 4) if m.any() else None
    return {"browsed_share": round(float(br.mean()), 4),
            "browsed": {"n": int(br.sum()), "champion": rate(hc, br), "intent": rate(hi, br)},
            "not_browsed": {"n": int((~br).sum()), "champion": rate(hc, ~br), "intent": rate(hi, ~br),
                            "lists_identical_to_champion": int(same[~br].sum()),
                            "lists_different": int((~same[~br]).sum())},
            "browsed_lists_identical_to_champion": int(same[br].sum())}


# ---------- driver ----------

def browsing_shoppers(ev: pd.DataFrame) -> list[str]:
    """Every shopper with any intent event (pre or post cutoff): includes future-only browsers, so a leak of
    post-cutoff events shows up without reading any test label."""
    return sorted(set(ev["shopper_id"].astype(str)))


def run(ds, cfg, reps: int = 1000, seed: int = 20261220, test_sample: Optional[int] = None,
        cls=IntentPopularity, parts: tuple[str, ...] = ("scramble", "labels", "probe", "robust")) -> dict[str, Any]:
    t0 = time.perf_counter()
    if ds.interactions is None:
        raise ValueError("no interactions loaded")
    qv = ds.split_purchases("validation").reset_index(drop=True)
    v_shoppers = qv["shopper_id"].astype(str).tolist()
    t_shoppers = browsing_shoppers(ds.interactions)
    if test_sample is not None and test_sample < len(t_shoppers):
        t_shoppers = sorted(np.random.default_rng(seed).choice(t_shoppers, test_sample, replace=False).tolist())
    rep: dict[str, Any] = {"run_utc": datetime.now(timezone.utc).isoformat(), "dataset_mode": cfg.dataset_mode,
                           "dataset_hash": ds.manifest.get("dataset_sha256"), "config_hash": cfg.config_hash,
                           "model_class": cls.__name__,
                           "settings": {"weights": cfg.scoring.intent_weights, "gamma": cfg.scoring.intent_gamma,
                                        "half_life_days": cfg.scoring.intent_half_life_days},
                           "validation_rows": len(qv), "test_list_shoppers": len(t_shoppers),
                           "test_policy": "lists only; no test hit computed, no test label read"}
    if "scramble" in parts:
        rep["event_scramble"] = {
            "validation": event_scramble(ds, cfg, "validation", v_shoppers, qv, cls, seed),
            "test": event_scramble(ds, cfg, "test", t_shoppers, None, cls, seed)}
    if "labels" in parts:
        rep["label_scramble"] = {"validation": label_scramble(ds, cfg, "validation", v_shoppers, cls, seed),
                                 "test": label_scramble(ds, cfg, "test", t_shoppers, cls, seed)}
    if "probe" in parts or "robust" in parts:
        cutoff = ds.split_start("validation")
        hist = ds.history_before("validation")
        champ = GlobalPopularity(ds.catalog, cfg).fit(hist, ds.shoppers)
        chal = fit_intent(ds, cfg, "validation", ds.interactions, cls, hist)
        lp = leak_probe(ds, cfg, champ, chal, qv, cutoff)
        hc, hi, lc, li = lp.pop("_hits")
        b = clustered_bootstrap(hc, hi, np.array(v_shoppers), reps=reps, seed=seed)
        rep["validation_reproduction"] = {"champion": round(float(hc.mean()), 4), "intent": round(float(hi.mean()), 4),
                                          "delta_pp": round(100 * b["delta"], 2),
                                          "ci95_pp": [round(100 * c, 2) for c in b["ci95"]]}
        rep["fairness"] = fairness(chal, qv, hc, hi, lc, li)
        if "probe" in parts:
            rep["leak_probe"] = lp
            rep["embargo"] = embargo(ds, cfg, qv, cutoff, hc)
        if "robust" in parts:
            rep["robustness"] = robustness(ds, cfg, qv, hc, reps, seed)
    checks = []
    if "event_scramble" in rep:
        checks += [rep["event_scramble"][s]["passed"] for s in ("validation", "test")]
    if "label_scramble" in rep:
        checks += [rep["label_scramble"][s]["passed"] for s in ("validation", "test")]
    if "fairness" in rep:
        checks.append(rep["fairness"]["not_browsed"]["lists_different"] == 0)
    rep["all_invariants_passed"] = bool(checks) and all(checks)
    rep["elapsed_s"] = round(time.perf_counter() - t0, 1)
    return rep


def to_markdown(r: dict[str, Any]) -> str:
    L = [f"# intent_popularity audit ({r['dataset_mode']}, {r['run_utc'][:19]}Z)", "",
         f"dataset {r['dataset_hash']} · config {r['config_hash']} · model class {r['model_class']} · "
         f"all invariants passed: **{r['all_invariants_passed']}** · {r['elapsed_s']} s", ""]
    for k in ("event_scramble", "label_scramble"):
        if k in r:
            L.append(f"## {k}")
            for s, v in r[k].items():
                if k == "event_scramble":
                    for n, c in v["variants"].items():
                        L.append(f"- {s} / {n}: rows {c['rows']}, changed {c['rows_changed']}, byte-identical {c['byte_identical']}")
                    pc = v["positive_control_cart_1s_before_cutoff"]
                    L.append(f"- {s} / positive control (cart 1 s before cutoff): changed {pc['rows_changed']} of {pc['rows']}")
                else:
                    for n, c in v["variants"].items():
                        L.append(f"- {s} / {n} ({v['rows_permuted']} purchase rows): rows {c['rows']}, "
                                 f"changed {c['rows_changed']}, byte-identical {c['byte_identical']}")
            L.append("")
    for k in ("validation_reproduction", "fairness", "leak_probe", "embargo", "robustness"):
        if k in r:
            L += [f"## {k}", "```json", json.dumps(r[k], indent=1, default=str), "```", ""]
    return "\n".join(L)


def main(argv: Optional[list[str]] = None) -> int:
    from framewise.config import load_config
    from framewise.data.adapter import load_dataset
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data-dir", default="data/track2")
    ap.add_argument("--config", default="config/track2_app.yaml")
    ap.add_argument("--reps", type=int, default=1000)
    ap.add_argument("--test-sample", type=int, default=None)
    ap.add_argument("--out", default="artifacts/agent_b")
    ap.add_argument("--parts", default="scramble,labels,probe,robust", help="comma list; run parts in separate processes to save memory")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    ds = load_dataset(a.data_dir, cfg)
    parts = tuple(x.strip() for x in a.parts.split(",") if x.strip())
    r = run(ds, cfg, reps=a.reps, test_sample=a.test_sample, parts=parts)
    Path(a.out).mkdir(parents=True, exist_ok=True)
    stem = Path(a.out) / f"intent_audit_{cfg.dataset_mode}_{'-'.join(parts)}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    stem.with_suffix(".json").write_text(json.dumps(r, indent=2, default=str), encoding="utf-8")
    stem.with_suffix(".md").write_text(to_markdown(r), encoding="utf-8")
    print(to_markdown(r))
    print(f"report {stem}.json")
    return 0 if r["all_invariants_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
