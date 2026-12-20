"""Track 2 trends: phrase -> theme -> exact catalogue match; cutoff, gaps, stance; never reaches the official rank."""
from __future__ import annotations

import ast
from pathlib import Path

import pandas as pd
import pytest

from framewise.track2 import trends as T

ROOT = Path(__file__).resolve().parents[1]


def _posts(rows):
    base = {"source_type": "x", "outlet": "", "author_handle": "@a", "title": "", "likes": 1, "shares": 0,
            "comments": 0, "language": "en"}
    return pd.DataFrame([base | {"post_id": f"P{i}", "published_at": d, "text": t} for i, (d, t) in enumerate(rows)])


def _cat():
    rows = [
        ("1", "Cherry Red Full Rim Square X eyeglasses", "eyeframe", "Square", "Full Rim", "Acetate", "Red", "Medium", 52, 40, 20, 1500, "2025-01-01"),
        ("2", "Wine Full Rim Round Y eyeglasses", "eyeframe", "Round", "Full Rim", "Metal", "Wine", "Wide", 50, 44, 18, 900, "2025-01-01"),
        ("3", "Red Full Rim Cat Eye Z sunglasses", "sunglasses", "Cat Eye", "Full Rim", "TR90", "Red", "Narrow", 58, 46, 25, 3000, "2026-12-10"),
        ("4", "Black Gradient Full Rim Aviator sunglasses", "sunglasses", "Aviator", "Full Rim", "Metal", "Black", "Medium", 58, 48, 24, 5500, "2025-01-01"),
    ]
    cols = ["product_id", "product_name", "classification", "frame_shape", "rim_type", "frame_material", "frame_color",
            "frame_size", "lens_width_mm", "lens_height_mm", "weight_g", "price", "launch_date"]
    return pd.DataFrame(rows, columns=cols)


def _orders():
    ts = pd.Timestamp("2026-11-30")
    return pd.DataFrame({"ts": [ts] * 3, "event_type": ["order"] * 3, "product_id": ["1", "2", "4"]})


@pytest.mark.parametrize("phrase,expected", [
    ("cherry-red glasses", {"colour": "red"}),
    ("lipstick-red sunnies", {"colour": "red", "type": "sunglasses"}),
    ("oversized square sunglasses", {"size": "oversized", "shape": "square", "type": "sunglasses"}),
    ("pearl-studded glasses", {"detail": ("pearl",)}),
    ("havana print", {"colour": "tortoise"}),           # 'print' alone must not become animal print
    ("hara chashma", {"colour": "green"}),               # Hinglish
    ("supra frames", {"rim": "half_rim"}),
    ("thick glasses", {}),                               # style word only: nothing the catalogue can express
])
def test_normalise(phrase, expected):
    assert T.normalise(phrase) == expected


@pytest.mark.parametrize("sentence,stance", [
    ("meanwhile baby pink specs feel a little dated now", "dismiss"),
    ("why can't i find navy glasses anywhere?", "want"),
    ("magnetic clip-on frames lene ka plan hai", "want"),
    ("obsessed with my new cobalt blue frames", "endorse"),
])
def test_stance(sentence, stance):
    assert T.stance_of(sentence) == stance


def test_hashtags_and_generic_heads_do_not_create_phrases():
    assert T.phrases(T.sentences("new specs day! went for cat eye frames this time #cateyeframes")[1]) == ["cat eye frames"]
    assert T.phrases("i love my glasses") == []


def test_cutoff_offtopic_min_posts_and_gap():
    posts = _posts([("2026-12-01", f"everyone is wearing cherry-red glasses now {i}") for i in range(5)]
                   + [("2026-12-02", f"saw her in pearl-studded glasses and had to copy {i}") for i in range(5)]
                   + [("2026-12-05", f"cherry-red glasses after cutoff {i}") for i in range(9)]   # after cutoff
                   + [("2026-12-01", "chunky sneakers are back")]                                    # off topic
                   + [("2026-12-01", "navy glasses")])                                               # below MIN_POSTS
    res = T.build(posts, _cat(), _orders())
    s = res["stats"]
    assert s["posts_after_cutoff_ignored"] == 9 and s["posts_off_topic"] == 1
    by = {t["theme"]: t for t in res["themes"]}
    assert set(by) == {"colour=red", "detail=pearl"}
    red, pearl = by["colour=red"], by["detail=pearl"]
    assert red["n_posts"] == 5 and red["evidence"] and all(e["published_at"] < "2026-12-04" for e in red["evidence"])
    # exact facts only: red family = Red + Wine; product 3 is red but launches after the cutoff
    assert set(red["product_ids"]) == {"1", "2"} and red["n_products_launching_after_cutoff"] == 1
    assert pearl["gap"] and pearl["product_ids"] == [] and pearl["status_estimate"] == "gap"
    assert red["status_estimate"] == "unknown (too few orders)"       # 2 orders < 20: no invented momentum


def test_sunglasses_twin_merges_into_bigger_theme():
    posts = _posts([("2026-12-01", f"my new lipstick-red sunnies {i}") for i in range(3)]
                   + [("2026-12-01", f"everyone is wearing red frames now {i}") for i in range(4)])
    res = T.build(posts, _cat(), _orders())
    assert [t["theme"] for t in res["themes"]] == ["colour=red"] and res["themes"][0]["n_posts"] == 7


def test_segments_count_only_available_products(tmp_path):
    posts = _posts([("2026-12-01", f"everyone is wearing red frames now {i}") for i in range(5)])
    res = T.build(posts, _cat(), _orders())
    seg = pd.DataFrame(res["segments"])
    assert seg["n_products"].sum() == 2 and len(seg) == 20     # 4 price tiers x 5 sizes, zeros kept = gaps
    paths = T.save(res, tmp_path)
    assert pd.read_csv(paths["mapping"])["product_id"].astype(str).tolist() == ["1", "2"]


def test_cli_missing_data_exits_2(tmp_path):
    assert T.main(["--data-dir", str(tmp_path), "--out", str(tmp_path / "o")]) == 2


# ---- trends never reach the official rank / submission
OFFICIAL = ["src/framewise/app.py", "src/framewise/rank", "src/framewise/verify", "src/framewise/swap",
            "src/framewise/track2/ranker.py", "src/framewise/track2/models.py", "src/framewise/track2/data.py",
            "src/framewise/track2/__main__.py"]


def _imports(path: Path) -> set[str]:
    mods = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            mods |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            mods.add((node.module or "") + ":" + ",".join(a.name for a in node.names))
    return mods


@pytest.mark.parametrize("target", OFFICIAL)
def test_official_rank_code_never_imports_trends(target):
    p = ROOT / target
    files = [p] if p.is_file() else sorted(p.rglob("*.py"))
    for f in files:
        assert not any("trends" in m for m in _imports(f)), f"{f} imports trends"


def test_recommend_frames_unchanged_after_trends_run(tmp_path, monkeypatch):
    from framewise.app import Framewise
    from framewise.config import load_config
    from framewise.data.adapter import load_dataset
    data = ROOT / "data" / "synthetic"
    if not (data / "catalog.csv").exists():
        pytest.skip("fixture not extracted")
    cfg = load_config(ROOT / "config" / "fixture.yaml")
    ds = load_dataset(data, cfg)

    def picks(db):
        fw = Framewise(ds, cfg, str(tmp_path / db))
        sid = fw.create_session("SYN00001", "SYN00001").data["session_id"]
        rev = fw.get_session("SYN00001", sid).data["revision"]
        fw.update_preferences("SYN00001", sid, {"kind": "size_band", "value": "medium"}, rev, True)
        out = fw.recommend_frames("SYN00001", sid).data["frame_ids"]
        fw.close()
        return out

    before = picks("a.sqlite3")
    T.save(T.build(_posts([("2026-12-01", f"everyone is wearing red frames now {i}") for i in range(5)]),
                   _cat(), _orders()), tmp_path / "trends")
    assert picks("b.sqlite3") == before and len(before) > 0
