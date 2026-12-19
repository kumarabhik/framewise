from framewise.feedback import affinity, rerank

ATTRS = {
    "F1": {"shape": "rectangle", "colour": "black", "material": "acetate", "frame_type": "full_rim"},
    "F2": {"shape": "round", "colour": "gold", "material": "metal", "frame_type": "half_rim"},
    "F3": {"shape": "round", "colour": "red", "material": "metal", "frame_type": "half_rim"},
    "F4": {"shape": "aviator", "colour": "gold", "material": "metal", "frame_type": "full_rim"},
}
POOL = ["F1", "F4", "F2", "F3"]


def test_no_engagement_keeps_base_order():
    ids, why = rerank(POOL, ATTRS, affinity([], ATTRS), k=3)
    assert ids == ["F1", "F4", "F2"]


def test_likes_lift_matching_attributes_and_only_permute_pool():
    aff = affinity([("like", "F3"), ("click", "F2")], ATTRS)
    ids, why = rerank(POOL, ATTRS, aff, k=4)
    assert set(ids) <= set(POOL) and len(ids) == len(set(ids))
    assert ids.index("F2") < ids.index("F4")  # engaged attributes overtake a higher-base frame
    assert why["F3"]["affinity"] > why["F4"]["affinity"] > why["F1"]["affinity"] == 0
    assert "shape=round" in why["F3"]["because"]


def test_like_outweighs_click():
    a = affinity([("like", "F2"), ("click", "F1")], ATTRS)
    assert a["shape"]["round"] > a["shape"]["rectangle"]


def test_unknown_events_and_frames_ignored():
    assert affinity([("impression", "F1"), ("like", "NOPE")], ATTRS) == {}


def test_deterministic():
    aff = affinity([("like", "F4")], ATTRS)
    assert rerank(POOL, ATTRS, aff) == rerank(POOL, ATTRS, aff)
