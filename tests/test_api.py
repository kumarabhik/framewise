"""Web API is a thin adapter over guarded skills: happy path, unknown input, poisoned actor/IDs, no side effects."""
from __future__ import annotations

import uuid
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from framewise.config import load_config  # noqa: E402
from framewise.data.adapter import load_dataset  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"
pytestmark = pytest.mark.skipif(not (DATA / "catalog.csv").exists(), reason="fixture not extracted")
U, OTHER = "SYN00001", "SYN00002"


@pytest.fixture(scope="module")
def ds():
    return load_dataset(DATA, load_config(ROOT / "config" / "fixture.yaml"))


@pytest.fixture()
def fw(ds, tmp_path, monkeypatch):
    from framewise.app import Framewise
    monkeypatch.setenv("FRAMEWISE_SEARCH_BACKEND", "tfidf")
    a = Framewise(ds, load_config(ROOT / "config" / "fixture.yaml"), str(tmp_path / "w.sqlite3"))
    yield a
    a.close()


@pytest.fixture()
def client(fw):
    from framewise.api import create_api
    fid = str(fw.ds.catalog["frame_id"].iloc[0])
    return TestClient(create_api(fw, {fid: {"front": "https://example.invalid/a.jpg", "side": None}}))


def _h(who=U):
    return {"X-Actor": who}


def _session(client, who=U):
    r = client.post("/api/session", json={"shopper_id": who}, headers=_h(who)).json()
    assert r["status"] == "OK"
    return r["data"]["session_id"]


def _set_band(client, sid, band="medium", who=U):
    rev = client.get(f"/api/session/{sid}", headers=_h(who)).json()["data"]["revision"]
    r = client.post(f"/api/session/{sid}/preferences", headers=_h(who),
                    json={"op": {"kind": "size_band", "value": band}, "expected_revision": rev, "confirmed": True}).json()
    assert r["status"] == "OK", r
    return r["data"]["revision"]


def test_meta_lists_facets_and_bands(client):
    m = client.get("/api/meta").json()
    assert m["bands"] == ["small", "medium", "large"]
    assert set(m["facets"]) == {"shape", "colour", "material", "frame_type"}
    assert m["n_frames"] > 0 and m["price"]["min"] > 0


def test_recommend_returns_verified_frames_with_details(client, fw):
    g = _session(client, "GUEST-web1")  # guest: no band on file -> ASK, never a guessed size
    assert client.post(f"/api/session/{g}/recommend", headers=_h("GUEST-web1")).json()["status"] == "ASK"
    sid = _session(client)
    _set_band(client, sid)
    r = client.post(f"/api/session/{sid}/recommend", headers=_h()).json()
    assert r["status"] == "OK" and r["data"]["verifier"]["passed"]
    ids = r["data"]["frame_ids"]
    assert 0 < len(ids) <= 10 and len(set(ids)) == len(ids)
    assert set(r["frames"]) == set(ids)
    assert all(f["size_band"] == "medium" for f in r["frames"].values())


def test_trace_exposes_timing_without_ids(client):
    sid = _session(client)
    _set_band(client, sid)
    r = client.post(f"/api/session/{sid}/recommend", headers=_h()).json()
    steps = client.get(f"/api/trace/{r['trace_id']}").json()
    assert {"recommend_frames", "rank", "verify_top10"} <= {s["skill"] for s in steps}
    assert all(set(s) == {"skill", "status", "elapsed_ms", "guard", "verifier"} for s in steps)
    assert sid not in str(steps) and U not in str(steps)


@pytest.mark.parametrize("headers", [{}, {"X-Actor": OTHER}])
def test_other_or_missing_actor_cannot_use_session(client, fw, headers):
    sid = _session(client)
    before = fw.repo.one("SELECT revision FROM session WHERE session_id=?", (sid,))["revision"]
    r = client.post(f"/api/session/{sid}/preferences", headers=headers,
                    json={"op": {"kind": "size_band", "value": "large"}, "expected_revision": before, "confirmed": True})
    if not headers:
        assert r.status_code == 401
    else:
        assert r.json()["status"] == "BLOCK" and "NOT_OWNER" in r.json()["reasons"]
    assert fw.repo.one("SELECT revision FROM session WHERE session_id=?", (sid,))["revision"] == before


def test_cannot_open_someone_elses_session(client):
    r = client.post("/api/session", json={"shopper_id": OTHER}, headers=_h(U)).json()
    assert r["status"] == "BLOCK" and "NOT_OWNER" in r["reasons"]


def test_unconfirmed_and_stale_preference_blocked(client, fw):
    sid = _session(client)
    rev = _set_band(client, sid)
    op = {"kind": "lock", "attribute": "shape", "value": "round"}
    a = client.post(f"/api/session/{sid}/preferences", headers=_h(),
                    json={"op": op, "expected_revision": rev, "confirmed": False}).json()
    b = client.post(f"/api/session/{sid}/preferences", headers=_h(),
                    json={"op": op, "expected_revision": rev - 1, "confirmed": True}).json()
    assert a["status"] == "BLOCK" and b["status"] == "BLOCK"
    assert "STALE_REVISION" in b["reasons"]
    assert fw.get_session(U, sid).data["locks"] == {}


def test_extra_fields_and_unknown_frame_rejected(client):
    sid = _session(client)
    r = client.post(f"/api/session/{sid}/preferences", headers=_h(),
                    json={"op": {}, "expected_revision": 1, "confirmed": True, "approve": True})
    assert r.status_code == 422
    assert client.get("/api/frames/NOPE").status_code == 404


def test_try_on_poisoned_frame_blocked_and_valid_one_pending(client, fw):
    sid = _session(client)
    _set_band(client, sid)
    rec = client.post(f"/api/session/{sid}/recommend", headers=_h()).json()["data"]
    out_of_snapshot = next(f for f in fw.ds.catalog["frame_id"] if f not in rec["frame_ids"])
    bad = client.post(f"/api/session/{sid}/try-on/propose", headers=_h(),
                      json={"frame_id": out_of_snapshot, "snapshot_id": rec["snapshot_id"]}).json()
    assert bad["status"] == "BLOCK"
    p = client.post(f"/api/session/{sid}/try-on/propose", headers=_h(),
                    json={"frame_id": rec["frame_ids"][0], "snapshot_id": rec["snapshot_id"]}).json()
    assert p["status"] == "OK"
    key = str(uuid.uuid4())
    body = {"proposal_id": p["data"]["proposal_id"], "confirmation_digest": p["data"]["confirmation_digest"],
            "idempotency_key": key, "expected_revision": p["data"]["revision"]}
    forged = client.post(f"/api/session/{sid}/try-on/confirm", headers=_h(),
                         json=body | {"confirmation_digest": "0" * 64}).json()
    assert forged["status"] == "BLOCK"
    ok = client.post(f"/api/session/{sid}/try-on/confirm", headers=_h(), json=body).json()
    assert ok["status"] == "OK" and ok["data"]["action_status"] == "PENDING_SANDBOX"
    again = client.post(f"/api/session/{sid}/try-on/confirm", headers=_h(), json=body).json()
    assert again["data"]["replay"] is True
    assert fw.repo.one("SELECT COUNT(*) n FROM action_request WHERE session_id=?", (sid,))["n"] == 1


def test_search_never_writes_preferences(client, fw):
    sid = _session(client)
    _set_band(client, sid)
    r = client.post(f"/api/session/{sid}/search", headers=_h(), json={"text": "black round metal under 3000"}).json()
    assert r["status"] in ("OK", "ASK", "NO_MATCH")
    assert set(r["frames"]) == set(r["data"].get("frame_ids") or [])
    s = fw.get_session(U, sid).data
    assert s["locks"] == {} and s["budget"] is None


def test_image_urls_are_display_only(client, fw):
    fid = str(fw.ds.catalog["frame_id"].iloc[0])
    f = client.get(f"/api/frames/{fid}").json()
    assert f["image"] == "https://example.invalid/a.jpg" and f["side_image"] is None


def test_popular_is_band_strict_verified_and_sorted(client, fw):
    r = client.get("/api/popular?band=medium").json()
    fs = r["frames"]
    assert r["verifier"]["passed"] and 0 < len(fs) <= 10
    assert all(f["size_band"] == "medium" for f in fs)
    assert len({f["frame_id"] for f in fs}) == len(fs)
    counts = [f["past_purchases"] for f in fs]
    assert counts == sorted(counts, reverse=True)
    allsz = client.get("/api/popular").json()
    assert allsz["scope"] == "all sizes" and allsz["verifier"]["passed"]
    assert client.get("/api/popular?band=huge").status_code == 422
    nxt = client.get("/api/popular?band=medium&skip=10").json()
    assert nxt["verifier"]["passed"] and not ({f["frame_id"] for f in nxt["frames"]} & {f["frame_id"] for f in fs})
    assert all(f["size_band"] == "medium" for f in nxt["frames"])


def test_load_images_reads_only_https(tmp_path):
    from framewise.api import load_images
    (tmp_path / "x.csv").write_text("product_id,image_url,side_image_url\nA,https://c/a.jpg,javascript:x\nB,,\n")
    assert load_images(tmp_path) == {"A": {"front": "https://c/a.jpg", "side": None}, "B": {"front": None, "side": None}}


def test_trends_endpoint_absent_and_present(fw, tmp_path):
    from framewise.api import create_api, load_trends
    assert TestClient(create_api(fw)).get("/api/trends").json()["available"] is False
    assert load_trends(tmp_path) is None
    import json as _j
    (tmp_path / "themes.json").write_text(_j.dumps({"stats": {"cutoff": "2026-12-04"}, "segments": [],
        "themes": [{"theme": "detail=pearl", "label": "Pearl frames", "gap": True, "product_ids": [], "top_products": []}]}))
    r = TestClient(create_api(fw, trends=load_trends(tmp_path))).get("/api/trends").json()
    assert r["available"] and r["themes"][0]["label"] == "Pearl frames" and "product_ids" not in r["themes"][0]


def test_meta_band_sizes_are_catalogue_medians(fw):
    from framewise.api import create_api
    m = TestClient(create_api(fw)).get("/api/meta").json()
    assert set(m["band_sizes"]) == set(m["bands"])
    cat = fw.ds.catalog
    for b, row in m["band_sizes"].items():
        w = cat.loc[cat["size_band"] == b, "frame_width_mm"].dropna()
        assert row["n"] == len(w)
        assert row["frame_width"] == (round(float(w.median())) if len(w) else None)


def test_concurrent_reads_during_writes_do_not_collide(tmp_path):
    """Regression (seen live 20 Dec): parallel GET relaxations during guarded preference writes -> sqlite
    'cannot start a transaction within a transaction' 500s. The API serialises skill calls."""
    from concurrent.futures import ThreadPoolExecutor
    from fastapi.testclient import TestClient
    from framewise.api import create_api
    from framewise.app import Framewise
    from framewise.config import load_config
    from framewise.data.adapter import load_dataset
    root = Path(__file__).resolve().parents[1]
    cfg = load_config(root / "config" / "fixture.yaml")
    fw = Framewise(load_dataset(root / "data" / "synthetic", cfg), cfg, str(tmp_path / "c.sqlite3"))
    c = TestClient(create_api(fw))
    h = {"X-Actor": "GUEST-conc"}
    sid = c.post("/api/session", json={"shopper_id": "GUEST-conc"}, headers=h).json()["data"]["session_id"]

    def write(i):
        rev = c.get(f"/api/session/{sid}", headers=h).json()["data"]["revision"]
        return c.post(f"/api/session/{sid}/preferences", headers=h,
                      json={"op": {"kind": "budget", "value": 1000 + i}, "expected_revision": rev, "confirmed": True}).status_code

    def read(_):
        return c.get(f"/api/session/{sid}/relaxations", headers=h).status_code

    with ThreadPoolExecutor(8) as ex:
        codes = list(ex.map(lambda i: write(i) if i % 2 else read(i), range(40)))
    assert all(code == 200 for code in codes), codes
    fw.close()
