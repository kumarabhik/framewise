"""JSON API for the interactive web shop (web/). A thin adapter: every route forwards to an existing
Framewise skill; nothing here ranks, filters, approves or writes domain rows on its own.

Identity: like the Streamlit UI, the shopper ID chosen in the browser is the actor (synthetic role identity,
sent as the X-Actor header). This is NOT authentication; the guard still enforces owner/revision/confirmation.

Product photos: the Odin source rows carry Lenskart image URLs. They are loaded here for display only and are
never a ranking feature. The browser fetches them from the CDN; nothing is downloaded or re-hosted.

Run: python -m framewise api --data-dir data/odin --config config/odin.yaml   (then open http://127.0.0.1:8000)
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Optional

import pandas as pd
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from framewise.schemas import LOCK_KEYS, SkillResult
from framewise.trace import redact

WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"
FRAME_FIELDS = ("frame_id", "frame_name", "shape", "colour", "material", "frame_type", "size_band", "price_inr",
                "frame_width_mm", "lens_width_mm", "bridge_mm", "temple_length_mm", "product_gender")


def _num(v: Any) -> Any:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    return v.item() if hasattr(v, "item") else v


def load_images(data_dir: str | Path) -> dict[str, dict[str, Optional[str]]]:
    """product_id -> {front, side} from an Odin flat CSV, if present. Display only."""
    out: dict[str, dict[str, Optional[str]]] = {}
    for p in sorted(Path(data_dir).glob("*.csv")):
        head = pd.read_csv(p, nrows=0).columns
        if not {"product_id", "image_url"} <= set(head):
            continue
        cols = ["product_id", "image_url"] + (["side_image_url"] if "side_image_url" in head else [])
        df = pd.read_csv(p, usecols=cols, dtype=str).drop_duplicates("product_id")
        for r in df.itertuples(index=False):
            front = r.image_url if isinstance(r.image_url, str) and r.image_url.startswith("https://") else None
            side = getattr(r, "side_image_url", None)
            side = side if isinstance(side, str) and side.startswith("https://") else None
            out[str(r.product_id)] = {"front": front, "side": side}
    return out


# ---------------------------------------------------------------- request bodies (typed, extra fields refused)
class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SessionIn(_Body):
    shopper_id: str = Field(min_length=1, max_length=64)


class PrefIn(_Body):
    op: dict[str, Any]
    expected_revision: int
    confirmed: bool = False


class TextIn(_Body):
    text: str = Field(max_length=500)


class AltIn(_Body):
    original_id: str = Field(max_length=64)
    locks: dict[str, str] = Field(default_factory=dict)


class ProposeIn(_Body):
    frame_id: str = Field(max_length=64)
    snapshot_id: Optional[str] = None
    assessment_id: Optional[str] = None


class HandoffIn(_Body):
    frame_ids: list[str] = Field(min_length=1, max_length=3)
    snapshot_id: Optional[str] = None
    expected_revision: int
    confirmed: bool = False
    idempotency_key: str = Field(min_length=8, max_length=128)


class RedeemIn(_Body):
    code: str = Field(min_length=1, max_length=32)


class ObserveIn(_Body):
    event_id: str = Field(min_length=1, max_length=64)
    offered_frame_id: str
    outcome: str
    scanned_frame_id: Optional[str] = None
    substitution_reason: Optional[str] = None
    stage: str = "not_recorded"
    issue: str = "none"
    liked: str = "unknown"
    supersedes: Optional[str] = None


class ConfirmIn(_Body):
    proposal_id: str
    confirmation_digest: str
    idempotency_key: str = Field(min_length=8, max_length=128)
    expected_revision: int


def load_trends(trends_dir: str | Path) -> Optional[dict]:
    """Saved output of `python -m framewise.track2.trends` + display rows for its top products. Display only:
    the trends view is separate from the picks and never feeds any ranking."""
    p = Path(trends_dir) / "themes.json"
    if not p.is_file():
        return None
    res = json.loads(p.read_text(encoding="utf-8"))
    ids = {i for t in res["themes"] for i in t.get("top_products", [])}
    cat_path = Path(res.get("source", {}).get("catalog", ""))
    products = {}
    if ids and cat_path.is_file():
        cols = ["product_id", "product_name", "frame_shape", "frame_color", "frame_material", "classification", "price", "image_url"]
        cat = pd.read_parquet(cat_path, columns=cols)
        cat["product_id"] = cat["product_id"].astype(str)
        for r in cat[cat["product_id"].isin(ids)].itertuples(index=False):
            img = r.image_url if isinstance(r.image_url, str) and r.image_url.startswith("https://") else None
            products[r.product_id] = {"product_id": r.product_id, "name": r.product_name, "shape": r.frame_shape,
                                      "colour": r.frame_color, "material": r.frame_material, "type": r.classification,
                                      "price_inr": _num(r.price), "image": img}
    return {"stats": res["stats"], "source": res.get("source", {}), "products": products,
            "themes": [{k: v for k, v in t.items() if k != "product_ids"} for t in res["themes"]],
            "segments": res.get("segments", [])}


class _Serialized:
    """FastAPI runs sync routes on a thread pool, but Framewise holds ONE sqlite connection whose explicit
    transactions must not interleave (seen live: a read during a guarded write -> "cannot start a transaction
    within a transaction"). Every skill call goes through one re-entrant lock; plain attributes pass through."""

    def __init__(self, fw):
        import threading
        self._fw, self._lock = fw, threading.RLock()

    def __getattr__(self, name):
        attr = getattr(self._fw, name)
        if not callable(attr):
            return attr

        def call(*a, **kw):
            with self._lock:
                return attr(*a, **kw)
        return call


def create_api(fw, images: Optional[dict] = None, trends: Optional[dict] = None) -> FastAPI:
    fw = fw if isinstance(fw, _Serialized) else _Serialized(fw)
    images = images or {}
    cat = fw.ds.catalog.drop_duplicates("frame_id").set_index("frame_id", drop=False)
    api = FastAPI(title="Framewise web API", docs_url="/api/docs", openapi_url="/api/openapi.json")

    def frame(fid: str) -> Optional[dict]:
        if fid not in cat.index:
            return None
        row = cat.loc[fid]
        f = {k: _num(row.get(k)) for k in FRAME_FIELDS}
        f["image"] = images.get(fid, {}).get("front")
        f["side_image"] = images.get(fid, {}).get("side")
        f["past_purchases"] = int(fw.counts.get(fid, 0))
        return f

    def out(r: SkillResult, extra: Optional[dict] = None) -> dict:
        d = r.model_dump(mode="json")
        ids = list(d["data"].get("frame_ids") or [])
        ids += [a["frame_id"] for a in d["data"].get("alternatives") or []]
        if d["data"].get("original_id"):
            ids.append(d["data"]["original_id"])
        d["frames"] = {i: f for i in dict.fromkeys(ids) if (f := frame(i))}
        return d | (extra or {})

    def actor_of(x_actor: Optional[str]) -> str:
        if not x_actor:
            raise HTTPException(401, "X-Actor header required (synthetic shopper identity)")
        return x_actor

    def band_sizes():
        """Median front measurements (mm) of catalogue frames in each band, from frames that state them.
        Display only (draws the size picker); never used to rank or filter."""
        out = {}
        for b in fw.cfg.size_policy.bands:
            g = cat[cat["size_band"] == b]
            row = {"n": int(g["frame_width_mm"].notna().sum()) if "frame_width_mm" in g else 0}
            for k, col in (("frame_width", "frame_width_mm"), ("lens_width", "lens_width_mm"), ("bridge", "bridge_mm")):
                v = g[col].dropna() if col in g else g.iloc[0:0]
                row[k] = _num(round(float(v.median()))) if len(v) else None
            out[b] = row
        return out

    @api.get("/api/meta")
    def meta():
        facets = {k: sorted(str(v) for v in cat[k].dropna().unique()) for k in LOCK_KEYS}
        price = cat["price_inr"].dropna()
        return {"bands": list(fw.cfg.size_policy.bands), "lock_keys": list(LOCK_KEYS), "facets": facets,
                "price": {"min": _num(price.min()), "max": _num(price.max())} if len(price) else None,
                "band_sizes": band_sizes(),
                "n_frames": int(len(cat)), "images": bool(images), "versions": fw.versions,
                "identity_note": "Synthetic shopper identity chosen in the browser; not authentication."}

    @api.get("/api/shoppers")
    def shoppers(limit: int = 24):
        counts = fw.ds.purchases["shopper_id"].value_counts()
        sh = fw.ds.shoppers.set_index("shopper_id")
        ids = list(counts.index[: max(1, min(limit, 100))])
        return [{"shopper_id": i, "past_orders": int(counts[i]),
                 "face_shape": _num(sh.loc[i].get("face_shape")) if i in sh.index else None} for i in ids]

    @api.get("/api/popular")
    def popular(band: Optional[str] = None, limit: int = 10, skip: int = 0):
        """Browse carousel: most-bought frames (past purchase counts), strictly in `band` when given, else across
        all sizes (labelled). `skip` drops the first N (the shop page skips the 10 already shown as picks).
        Same popularity model + independent verifier as the picks; read-only, no session."""
        from framewise.verify.rank import verify_top10
        if band is not None and band not in fw.cfg.size_policy.bands:
            raise HTTPException(422, "UNKNOWN_SIZE_BAND")
        k = max(1, min(limit, fw.cfg.scoring.top_k))
        skip = max(0, min(skip, 100))
        res = fw.models["global_popularity"].rank(band, "x", allow_unbanded=band is None, top_k=skip + k)
        ids = res.frame_ids[skip:]
        chk = verify_top10(ids, band, None, fw.snap, k, allow_unbanded=band is None)
        if not chk.passed:  # never show an unverified list
            return {"band": band, "frames": [], "verifier": chk.model_dump()}
        return {"band": band, "scope": f"size {band}" if band else "all sizes", "skip": skip,
                "verifier": chk.model_dump(), "frames": [frame(i) for i in ids]}

    @api.get("/api/trends")
    def trends_view():
        if not trends:
            return {"available": False,
                    "how": "python -m framewise.track2.trends --data-dir data/track2 --out artifacts/track2/trends"}
        return {"available": True, **trends}

    @api.get("/api/frames/{fid}")
    def frame_detail(fid: str):
        f = frame(fid)
        if not f:
            raise HTTPException(404, "UNKNOWN_FRAME")
        return f

    @api.post("/api/session")
    def create_session(b: SessionIn, x_actor: Optional[str] = Header(None)):
        return out(fw.create_session(actor_of(x_actor), b.shopper_id))

    @api.get("/api/session/{sid}")
    def get_session(sid: str, x_actor: Optional[str] = Header(None)):
        return out(fw.get_session(actor_of(x_actor), sid))

    @api.post("/api/session/{sid}/preferences")
    def prefs(sid: str, b: PrefIn, x_actor: Optional[str] = Header(None)):
        return out(fw.update_preferences(actor_of(x_actor), sid, b.op, b.expected_revision, b.confirmed))

    @api.post("/api/session/{sid}/recommend")
    def recommend(sid: str, x_actor: Optional[str] = Header(None)):
        return out(fw.recommend_frames(actor_of(x_actor), sid))

    @api.get("/api/session/{sid}/relaxations")
    def relaxations(sid: str, x_actor: Optional[str] = Header(None)):
        """Read-only "smallest change" offers when filters leave too few frames."""
        d = out(fw.suggest_relaxations(actor_of(x_actor), sid))
        for o in d["data"].get("offers") or []:
            d["frames"].update({i: f for i in o["example_ids"] if (f := frame(i))})
        return d

    @api.post("/api/session/{sid}/variety")
    def variety(sid: str, lam: float = 0.8, x_actor: Optional[str] = Header(None)):
        """Optional "More variety" view (MMR). Separate from the official picks."""
        return out(fw.diverse_picks(actor_of(x_actor), sid, lam))

    @api.post("/api/session/{sid}/search")
    def search(sid: str, b: TextIn, x_actor: Optional[str] = Header(None)):
        return out(fw.ai_search(actor_of(x_actor), sid, b.text))

    @api.post("/api/session/{sid}/interpret")
    def interpret(sid: str, b: TextIn, x_actor: Optional[str] = Header(None)):
        return out(fw.interpret_text(actor_of(x_actor), sid, b.text))

    @api.post("/api/session/{sid}/alternatives")
    def alternatives(sid: str, b: AltIn, x_actor: Optional[str] = Header(None)):
        return out(fw.find_alternatives(actor_of(x_actor), sid, b.original_id, b.locks))

    @api.post("/api/session/{sid}/try-on/propose")
    def propose(sid: str, b: ProposeIn, x_actor: Optional[str] = Header(None)):
        return out(fw.propose_try_on(actor_of(x_actor), sid, b.frame_id, b.snapshot_id, b.assessment_id))

    @api.post("/api/session/{sid}/try-on/confirm")
    def confirm(sid: str, b: ConfirmIn, x_actor: Optional[str] = Header(None)):
        return out(fw.confirm_try_on(actor_of(x_actor), sid, b.proposal_id, b.confirmation_digest,
                                     b.idempotency_key, b.expected_revision))

    # ---- Innovation 5: "Try these in store" (sandbox). Associates are synthetic "STORE-..." actors.
    @api.post("/api/session/{sid}/handoff")
    def handoff_create(sid: str, b: HandoffIn, x_actor: Optional[str] = Header(None)):
        return out(fw.handoff_create(actor_of(x_actor), sid, b.frame_ids, b.snapshot_id, b.expected_revision,
                                     b.confirmed, b.idempotency_key))

    @api.get("/api/handoff/{hid}")
    def handoff_status(hid: str, x_actor: Optional[str] = Header(None)):
        return out(fw.handoff_status(actor_of(x_actor), hid))

    @api.post("/api/handoff/{hid}/revoke")
    def handoff_revoke(hid: str, x_actor: Optional[str] = Header(None)):
        return out(fw.handoff_revoke(actor_of(x_actor), hid))

    @api.post("/api/store/redeem")
    def handoff_redeem(b: RedeemIn, x_actor: Optional[str] = Header(None)):
        return out(fw.handoff_redeem(actor_of(x_actor), b.code))

    @api.post("/api/store/handoff/{hid}/observe")
    def handoff_observe(hid: str, b: ObserveIn, x_actor: Optional[str] = Header(None)):
        return out(fw.handoff_observe(actor_of(x_actor), hid, b.event_id, b.offered_frame_id, b.outcome,
                                      b.scanned_frame_id, b.substitution_reason, b.stage, b.issue, b.liked,
                                      b.supersedes))

    @api.get("/api/trace/{trace_id}")
    def trace(trace_id: str):
        """Step timing and guard/verifier evidence only; inputs/outputs and IDs are not returned."""
        return [{"skill": t["skill"], "status": t["status"], "elapsed_ms": round(float(t["elapsed_ms"]), 2),
                 "guard": redact(t.get("guard")), "verifier": redact(t.get("verifier"))}
                for t in fw.repo.get_trace(trace_id)]

    if WEB_DIST.is_dir():
        api.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

        @api.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            p = (WEB_DIST / path).resolve()
            if path and p.is_file() and WEB_DIST in p.parents:
                return FileResponse(p)
            return FileResponse(WEB_DIST / "index.html")

    return api


def serve(data_dir: str, config: str, db: str, host: str = "127.0.0.1", port: int = 8000,
          trends_dir: str = "artifacts/track2/trends") -> int:
    import uvicorn

    from framewise.app import Framewise
    from framewise.config import load_config
    from framewise.data.adapter import load_dataset
    cfg = load_config(config)
    fw = Framewise(load_dataset(data_dir, cfg), cfg, db)
    if cfg.provider.name == "groq":
        import threading
        from framewise.planner import warm_groq
        threading.Thread(target=lambda: print(f"groq warm-up: {warm_groq(cfg.provider)}", flush=True), daemon=True).start()
    uvicorn.run(create_api(fw, load_images(data_dir), load_trends(trends_dir)), host=host, port=port)
    return 0
