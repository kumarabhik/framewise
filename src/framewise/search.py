"""Hybrid AI search: free text -> (typed hard filters) + (local semantic ranking) -> verified top 10.

Pipeline (every step traced):
  1. screen + interpret: the existing `interpret_text` skill (one bounded Bedrock call on the query text only when the
     provider is enabled, else the deterministic parser). The LLM never sees catalogue rows and never picks IDs.
  2. filters: proposed ops are applied ONLY when the interpreter's decision is ACCEPT. They apply to this search only
     (nothing is written to preferences). Merge with the saved session is strict: band stays the session band,
     exclusions are unioned, budget = min(saved, query); a query lock that conflicts with a saved lock or exclusion
     -> ASK (saved choices are never relaxed silently).
  3. vague text (no typed ops, only MODEL_ASKED / UNSUPPORTED_PROPERTY) -> no filters, semantic ranking only, labelled.
     Contradictions, several preferred values, negation words in vague text, injection markers -> ASK, no results.
  4. semantic ranking over ALL eligible frames with a LOCAL embedding model (all-MiniLM-L6-v2 from the local
     HuggingFace cache, offline) or TF-IDF fallback. Ties -> past-purchase popularity -> frame_id.
  5. the independent `verify_top10` checker runs on the merged restrictions; failure -> abstain.
  6. a recommendation_snapshot (model "ai_search:<backend>") is persisted, so try-on goes through the normal guard.

The descriptor glossary below is hand-written, generic eyewear STYLE vocabulary (not learned, not from any catalogue).
It deliberately has no physical claims (weight, durability, comfort, age suitability): the catalogue has no such data,
so words the interpreter flags as UNSUPPORTED_PROPERTY are removed from the semantic query and reported back.
"""
from __future__ import annotations

import os
import re
import time
from functools import lru_cache
from typing import Any, Optional

import numpy as np

from framewise.repository import dumps, new_id, now
from framewise.textparse import NEGATION as _NEG_WORDS
from framewise.schemas import LOCK_KEYS, Restrictions, SkillResult, Status
from framewise.verify.rank import passes, verify_top10

GLOSSARY: dict[str, dict[str, str]] = {
    "shape": {
        "aviator": "aviator pilot teardrop classic sporty cool",
        "cat_eye": "cat eye upswept feminine glamorous vintage retro chic",
        "geometric": "geometric hexagon angular modern edgy bold unique",
        "oval": "oval soft curved subtle gentle classic understated",
        "rectangle": "rectangle rectangular sharp professional office formal sleek business",
        "round": "round circular retro vintage intellectual soft quirky",
        "square": "square boxy bold strong statement structured",
    },
    "colour": {
        "black": "black dark classic formal timeless sleek",
        "blue": "blue navy cool calm",
        "brown": "brown tortoise warm earthy natural",
        "clear": "clear transparent crystal minimal invisible",
        "gold": "gold golden metallic luxe shiny premium",
        "green": "green olive fresh nature",
        "grey": "grey gray gunmetal silver neutral subtle",
        "pink": "pink rose blush playful cute",
        "purple": "purple violet lilac fun",
        "red": "red bold bright statement loud fiery",
    },
    "material": {
        "TR90": "TR90 sporty casual plastic",
        "acetate": "acetate thick plastic bold chunky",
        "metal": "metal wire thin minimal sleek",
        "mixed": "mixed combination metal and acetate browline hybrid",
    },
    "frame_type": {
        "full_rim": "full rim everyday",
        "half_rim": "half rim semi rimless browline professional",
        "rimless": "rimless frameless invisible minimal",
    },
}
# generic words that name the product, not a style: they carry no attribute signal and bias toward whatever
# glossary entry happens to share them (dev-set finding 2026-12-19, see evals/search_eval.py)
STOPWORDS = re.compile(r"\b(frames?|glasses|specs|spectacles|eyeglasses|eyewear|chashma|chashme|pair|something|"
                       r"want|looking|for|me|i|a|an|the|in|with|some|please|show|chahiye)\b", re.I)
# budget phrasing and numbers are handled as a typed budget filter, never as "meaning"
BUDGET_WORDS = re.compile(r"(₹|\brs\.?|\binr\b|\brupees?\b|\b\d+(\.\d+)?\s*k?\b|\b(tak|under|upto|up to|max|"
                          r"below|within|se kam|ke andar|less than|budget of|around)\b)", re.I)
_GLOSS_LC = {k: {v.lower(): d for v, d in vals.items()} for k, vals in GLOSSARY.items()}
NEGATION = re.compile(r"\b(" + "|".join(sorted((re.escape(w) for w in _NEG_WORDS | {"na"}), key=len, reverse=True))
                      + r")\b", re.I)
_VAGUE_OK = ("MODEL_ASKED", "UNSUPPORTED_PROPERTY")
MINILM = "sentence-transformers/all-MiniLM-L6-v2"


def _price_words(p: Optional[float]) -> str:
    if p is None or p != p:
        return ""
    return "budget affordable cheap value" if p < 1300 else ("premium luxury expensive" if p > 2500 else "mid range")


def frame_doc(row: dict[str, Any]) -> str:
    """Text used for semantic matching: attribute values + generic descriptors. No names, no IDs."""
    parts = []
    for k in LOCK_KEYS:
        v = row.get(k)
        if isinstance(v, str) and v:
            parts.append(v.replace("_", " ") + " " + _GLOSS_LC.get(k, {}).get(v.lower(), ""))
    parts.append(_price_words(row.get("price_inr")))
    return " ".join(p for p in parts if p).strip()


# ------------------------------------------------------------------ embedding backends (local only)
class _TfidfBackend:
    name = "tfidf"

    def __init__(self, docs: list[str]):
        from sklearn.feature_extraction.text import TfidfVectorizer
        vocab_text = docs + [" ".join(v.values()) for v in GLOSSARY.values()]
        self.vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True).fit(vocab_text)
        self.m = self.vec.transform(docs)

    def scores(self, query: str) -> np.ndarray:
        q = self.vec.transform([query])
        return (self.m @ q.T).toarray().ravel()


@lru_cache(maxsize=1)
def _minilm_model():
    """Load once per process (document embeddings are cached per catalogue separately)."""
    os.environ.setdefault("HF_HUB_OFFLINE", "1")  # never download at request time
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(MINILM, device="cpu", local_files_only=True)


class _MiniLMBackend:
    name = "minilm"

    def __init__(self, docs: list[str]):
        self.model = _minilm_model()
        self.m = self.model.encode(docs, normalize_embeddings=True, batch_size=64, show_progress_bar=False)

    def scores(self, query: str) -> np.ndarray:
        q = self.model.encode([query], normalize_embeddings=True, show_progress_bar=False)[0]
        return self.m @ q


@lru_cache(maxsize=4)
def _backend(kind: str, docs: tuple[str, ...]):
    """kind: auto | minilm | tfidf. auto tries the cached local MiniLM, falls back to TF-IDF (disclosed)."""
    if kind in ("auto", "minilm"):
        try:
            return _MiniLMBackend(list(docs)), ""
        except Exception as e:  # noqa: BLE001 - model absent / torch missing: disclosed fallback, never silent
            if kind == "minilm":
                raise
            return _TfidfBackend(list(docs)), f"MINILM_UNAVAILABLE_FALLBACK:{type(e).__name__}"
    return _TfidfBackend(list(docs)), ""


def semantic_query(text: str, excluded: dict[str, list[str]], unsupported: tuple[str, ...] = ()) -> str:
    """Drop negation words, excluded values and unsupported properties ('gold nahi' must not pull gold up;
    'lightweight' must not be matched when there is no weight data)."""
    q = BUDGET_WORDS.sub(" ", STOPWORDS.sub(" ", NEGATION.sub(" ", text or "")))
    for w in unsupported:
        q = re.sub(rf"\b{re.escape(w)}\b", " ", q, flags=re.I)
    for vals in excluded.values():
        for v in vals:
            q = re.sub(rf"\b{re.escape(v.replace('_', ' '))}\b|\b{re.escape(v)}\b", " ", q, flags=re.I)
    q = re.sub(r"[^\w\s-]", " ", q)
    return re.sub(r"\s+", " ", q).strip()


def merge_filters(session: Restrictions, ops: list[dict[str, Any]]) -> tuple[Optional[Restrictions], list[str]]:
    """Strict merge. Returns (merged, conflicts); conflicts non-empty -> caller must ASK."""
    locks = dict(session.locks)
    excl = {k: list(v) for k, v in session.exclusions.items()}
    allows = {k: list(v) for k, v in session.allows.items()}
    budget = session.budget_max
    conflicts: list[str] = []
    for op in ops:
        if op.get("kind") == "budget":
            q = float(op["value"])
            budget = q if budget is None else min(budget, q)
        elif op.get("kind") == "exclude":
            a, v = op["attribute"], str(op["value"]).lower()
            if locks.get(a) == v:
                conflicts.append(f"QUERY_EXCLUDES_SAVED_LOCK:{a}")
            excl.setdefault(a, [])
            if v not in excl[a]:
                excl[a].append(v)
        elif op.get("kind") == "lock":
            a, v = op["attribute"], str(op["value"]).lower()
            if a in locks and locks[a] != v:
                conflicts.append(f"QUERY_CONFLICTS_WITH_SAVED_LOCK:{a}")
            elif v in excl.get(a, []):
                conflicts.append(f"QUERY_CONFLICTS_WITH_SAVED_EXCLUSION:{a}")
            elif a in allows and v not in allows[a]:
                conflicts.append(f"QUERY_OUTSIDE_SAVED_ALLOW:{a}")
            else:
                locks[a] = v
    if conflicts:
        return None, conflicts
    return Restrictions(locks=locks, exclusions=excl, allows=allows, budget_max=budget), []


def ai_search(app, actor: str, sid: str, text: str, backend: Optional[str] = None) -> SkillResult:
    backend = backend or os.environ.get("FRAMEWISE_SEARCH_BACKEND", "auto")
    from framewise.flags import enabled
    tr = app._tracer()
    with tr.step("ai_search", chars=len(text or "")) as root:
        if not enabled("ENABLE_AI_SEARCH"):
            root.status = "NO_MATCH"
            return app._done(tr, Status.NO_MATCH, {"frame_ids": []}, ["FEATURE_DISABLED"])
        with tr.step("load_context") as st:
            s = app._state(actor, sid)
            st.status = "OK" if s else "BLOCK"
        if not s:
            root.status = "BLOCK"
            return app._done(tr, Status.BLOCK, reasons=["NOT_OWNER"])
        if s["band"] is None:
            root.status = "ASK"
            return app._done(tr, Status.ASK, {"frame_ids": [], "question": f"Choose a frame size first: "
                                                                           f"{app.cfg.size_policy.bands}"}, ["SIZE_BAND_UNKNOWN"])
        if not (text or "").strip():
            root.status = "ASK"
            return app._done(tr, Status.ASK, {"frame_ids": [], "question": "Describe the frames you want."}, ["EMPTY_QUERY"])
        with tr.step("interpret") as st:
            it = app.interpret_text(actor, sid, text)
            d = it.data
            st.out = {"status": it.status.value, "decision": d.get("decision"), "path": d.get("path"),
                      "provider_outcome": d.get("provider_outcome"), "interpret_trace_id": it.trace_id}
        reasons = list(it.reasons)
        ops = d.get("proposed_ops", [])
        accepted = it.status == Status.OK and d.get("decision") == "ACCEPT"
        vague = (not ops and it.status == Status.ASK and d.get("path") != "screen"
                 and all(r.startswith(_VAGUE_OK) for r in reasons) and not NEGATION.search(text))
        base = {"interpret": {"decision": d.get("decision"), "path": d.get("path"),
                              "provider_outcome": d.get("provider_outcome"), "proposed_ops": ops,
                              "reasons": reasons, "trace_id": it.trace_id}}
        if not accepted and not vague:
            root.status = "ASK"
            q = d.get("question") or "Could you say that differently? I could not turn it into safe filters."
            if any("MULTIPLE_PREFERRED" in r for r in reasons):
                q = "Pick one value per attribute (for example black OR brown), or search twice."
            return app._done(tr, Status.ASK, base | {"frame_ids": [], "question": q, "filters_applied": []},
                             reasons or ["NOT_APPLIED"])
        saved = app._restrictions(s)
        with tr.step("merge_filters") as st:
            merged, conflicts = merge_filters(saved, ops if accepted else [])
            st.out = {"applied_ops": ops if accepted else [], "conflicts": conflicts}
        if conflicts:
            root.status = "ASK"
            return app._done(tr, Status.ASK, base | {
                "frame_ids": [], "filters_applied": [],
                "question": "Your search conflicts with a saved choice (" + ", ".join(conflicts) +
                            "). Change it in Step 2 first; saved choices are never relaxed silently."}, conflicts)
        with tr.step("eligible_filter") as st:
            cat = app.ds.catalog
            rows = cat.to_dict("records")
            elig = [r for r in rows if (f := app.snap.get(str(r["frame_id"]))) is not None
                    and not passes(f, s["band"], merged)]
            st.out = {"eligible": len(elig)}
        if not elig:
            return app._done(tr, Status.NO_MATCH, base | {"frame_ids": [], "filters_applied": ops if accepted else [],
                                                          "restrictions": merged.model_dump()},
                             ["NO_ELIGIBLE_ITEMS_FOR_QUERY_AND_SAVED_FILTERS"])
        with tr.step("semantic_rank", backend=backend) as st:
            t0 = time.perf_counter()
            all_docs = tuple(sorted({frame_doc(r) for r in rows}))
            be, note = _backend(backend, all_docs)
            ignored = tuple(r.split(":", 1)[1] for r in reasons if r.startswith("UNSUPPORTED_PROPERTY:"))
            sq = semantic_query(text, merged.exclusions, ignored)
            sims = dict(zip(all_docs, be.scores(sq) if sq else np.zeros(len(all_docs))))
            scored = sorted(elig, key=lambda r: (-float(sims[frame_doc(r)]), -app.counts.get(str(r["frame_id"]), 0),
                                                 str(r["frame_id"])))
            top = scored[: app.cfg.scoring.top_k]
            ids = [str(r["frame_id"]) for r in top]
            st.out = {"backend": be.name, "fallback": note, "semantic_query_chars": len(sq),
                      "ms": round((time.perf_counter() - t0) * 1000, 2)}
        with tr.step("verify_top10") as st:
            chk = verify_top10(ids, s["band"], merged, app.snap, app.cfg.scoring.top_k)
            st.verifier = chk.model_dump()
            st.status = "OK" if chk.passed else "FAIL"
        if not chk.passed:
            root.status = "BLOCK"
            return app._done(tr, Status.BLOCK, base | {"frame_ids": [], "verifier": chk.model_dump()},
                             ["VERIFIER_FAILED_ABSTAIN"])
        why: dict[str, list[str]] = {}
        for r in top:
            fid = str(r["frame_id"])
            words = set(re.findall(r"[a-z0-9]+", sq.lower()))
            hits = [k.replace("_", " ") + "=" + str(r[k]) for k in LOCK_KEYS if isinstance(r.get(k), str) and
                    words & set(frame_doc({k: r[k]}).lower().split())]
            why[fid] = ([f"Matches your words: {', '.join(hits)}"] if hits else []) + ([
                f"Semantic similarity {float(sims[frame_doc(r)]):.2f} ({be.name}, local)"] if sq else [
                "No style words left after filters: ordered by popularity"]) + [
                f"{app.counts.get(fid, 0)} past purchases (tie-break)",
                f"Matches your size band: {s['band']}" + ("; meets every saved and searched filter" if
                                                          (merged.locks or merged.exclusions or merged.allows or merged.budget_max) else "")]
        model = f"ai_search:{be.name}"
        snap_id = new_id("sn")
        with tr.step("persist_snapshot") as st, app.repo.tx() as c:
            app.repo.insert(c, "recommendation_snapshot", {
                "snapshot_id": snap_id, "session_id": sid, "revision": s["revision"],
                "catalog_version": app.catalog_version, "model": model, "policy": app.cfg.size_policy.version or "",
                "band": s["band"], "frame_ids": dumps(ids), "reasons": dumps(why),
                "verifier": dumps(chk.model_dump()), "created_at": now()})
            st.effect_id = snap_id
        root.out = {"snapshot_id": snap_id, "n": len(ids), "mode": "hybrid" if accepted and ops else "semantic_only"}
        under = None if len(ids) >= app.cfg.scoring.top_k else f"ONLY_{len(elig)}_ELIGIBLE_FOR_QUERY_AND_SAVED_FILTERS"
        return app._done(tr, Status.OK, base | {
            "snapshot_id": snap_id, "frame_ids": ids, "reasons": why, "model": model, "backend": be.name,
            "backend_note": note, "mode": root.out["mode"], "filters_applied": ops if accepted else [],
            "restrictions": merged.model_dump(), "band": s["band"], "revision": s["revision"],
            "underfill_reason": under, "verifier": chk.model_dump(), "ignored_words": list(ignored),
            "note": ("Filters apply to this search only; save them in Step 2 to keep them." if accepted and ops else
                     "No filters understood; results are ordered by meaning only, within your saved filters.")},
            [] if accepted else reasons)
