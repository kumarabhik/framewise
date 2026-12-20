"""Track 2 trends task: trend posts -> themes -> catalogue products, and a gap list.

    python -m framewise.track2.trends --data-dir data/track2 --out artifacts/track2/trends

What it does, in order (every step deterministic, no LLM, no network):
1. Posts published before the cutoff (4 Dec 2026) only. Off-topic posts (no eyewear word) are dropped.
2. Eyewear phrases are read from each sentence: up to 3 modifier words before an eyewear noun
   ("cherry-red glasses", "oversized square sunglasses"). Each mention gets a stance from its own sentence:
   endorse (default), want ("can't find X anywhere", "need X", "lene ka plan") or dismiss ("feel dated", "retire").
3. A hand-written vocabulary (LEXICON below, reviewable) turns a phrase into catalogue attributes
   (colour family, shape, rim, material, sunglasses, measurable size/weight) and named details
   (pearl, chain, shield, ...). Phrases with the same attributes form one theme; themes need >= MIN_POSTS posts.
4. Products match a theme only by exact catalogue facts: attribute columns, numeric thresholds stated below,
   and for details a word in the product name. No similarity scores, no guessed matches.
   A theme with zero matching products in the whole catalogue is a GAP.
5. Status is an ESTIMATE from public order events before the cutoff: the matched products' order rate in the
   last 14 days vs the 28 days before, divided by the same ratio for the whole catalogue (removes the festive
   season). The organiser's answer key (trends_key.json) is hidden, so nothing here is scored.

Trends never feed the official rank or the Track 2 submission: nothing in rank/, track2.ranker/models or app.py
imports this module (tested).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

CUTOFF = pd.Timestamp("2026-12-04")
MIN_POSTS = 5
RECENT_DAYS, PRIOR_DAYS = 14, 28
RISING, FADING = 1.2, 0.85
OVERSIZED_LENS_MM = 57      # lens_width_mm >= 57: about the widest 10% of the catalogue
SLIM_LENS_HEIGHT_MM = 36    # lens_height_mm <= 36: the shallowest ~15%
LIGHT_WEIGHT_G = 14         # weight_g <= 14: the lightest ~10%
PRICE_TIERS = [(0, 999, "under 1,000"), (1000, 2499, "1,000-2,499"), (2500, 4999, "2,500-4,999"), (5000, 10**9, "5,000+")]

HEADS = {"glasses", "specs", "frames", "shades", "sunnies", "sunglasses", "chashma", "rims", "half-rims", "lenses",
         "chains", "temples", "shields", "shield", "goggles", "clubmasters", "aviators", "rectangles", "tortoiseshell",
         "acetate", "straps", "rimless", "look", "eyewear"}
GENERIC_HEADS = {"glasses", "specs", "frames", "shades", "sunnies", "sunglasses", "chashma", "eyewear", "look", "lenses", "rims"}
SUN_HEADS = {"shades", "sunnies", "sunglasses"}
EYEWEAR_WORDS = HEADS | {"eyeglasses", "sunglass", "frame", "spectacles", "eyewear"}
STOP = {"a", "an", "the", "my", "new", "of", "in", "on", "for", "to", "and", "or", "with", "is", "are", "was", "it", "this",
        "that", "these", "those", "your", "our", "their", "wearing", "wore", "went", "make", "made", "try", "need", "find",
        "spot", "see", "seeing", "saw", "love", "obsessed", "about", "how", "good", "look", "looks", "everyone", "everywhere",
        "anywhere", "buy", "where", "can't", "cannot", "why", "i", "me", "you", "we", "just", "now", "time", "more", "most",
        "best", "some", "any", "every", "all", "half", "pair", "pairs", "her", "his", "like", "than", "very", "so", "too",
        "hot", "take", "feed", "lene", "ka", "plan", "hai", "koi", "aur", "bhi", "ke", "ki", "wale", "wali", "copy", "had",
        "up", "out", "over", "into", "through", "be", "been", "go", "get", "got", "think", "thinking", "help", "choose",
        "outfit", "ideas", "minimal", "week", "season", "day", "really", "actually", "still", "again", "one", "upgrade"}
STYLE_WORDS = {"retro", "y2k", "70s", "90s", "quiet-luxury", "office", "nerd-chic", "thick", "bold", "statement", "classic",
               "chunky", "sporty", "futuristic", "vintage", "trendy", "cute", "iconic", "luxe", "cool", "subtle", "detail"}

# (pattern on the phrase, slot, value). Order matters: multiword / specific patterns first; matched text is consumed.
LEXICON: list[tuple[str, str, str]] = [
    (r"pearl[- ](?:studded|detail)|pearls?", "detail", "pearl"),
    (r"(?:glasses |eyewear |sunglass )?(?:chains?|straps?)|beaded", "detail", "chain"),
    (r"crystal-studded|studded|rhinestones?|diamante|bling|embellished", "detail", "embellished"),
    (r"leopard(?:-print)?|zebra(?:-stripe)?|cheetah|animal[- ]print", "detail", "animal_print"),
    (r"havana(?: print)?|tortoiseshell|tortoise|demi-amber|demi", "colour", "tortoise"),
    (r"love-heart|heart-shaped|hearts?", "detail", "heart"),
    (r"butterfly(?:-wing)?", "detail", "butterfly"),
    (r"(?:mountaineer )?side[- ]shields?|mountaineer|blinker-side|one-piece visor|visor|wraparound|shields?", "detail", "shield"),
    (r"steampunk|goggles", "detail", "goggles"),
    (r"magnetic clip-on|clip-on|2-in-1", "detail", "clip_on"),
    (r"gradient|fade-tint|ombre", "detail", "gradient"),
    (r"chrome-mirror|mirrored|mirror|reflective", "detail", "mirror"),
    (r"supra|half-rims?|half-frame|half-rim", "rim", "half_rim"),
    (r"browline|half-brow|clubmasters?", "shape", "clubmaster"),
    (r"rimless|frameless|invisible-frame|barely-there", "rim", "rimless"),
    (r"cat-eye|cat eye|winged|flicked", "shape", "cat_eye"),
    (r"aviators?", "shape", "aviator"),
    (r"hexagon|octagon(?:-ish)?|geometric|angular", "shape", "geometric"),
    (r"professor-round|round|gol", "shape", "round"),
    (r"rectangles?", "shape", "rectangle"),
    (r"square", "shape", "square"),
    (r"oval", "shape", "oval"),
    (r"rose-gold|rose gold", "colour", "rose_gold"),
    (r"golden|gold", "colour", "gold"),
    (r"silver", "colour", "silver"),
    (r"gunmetal", "colour", "gunmetal"),
    (r"lipstick-red|cherry-red|wine-red|maroon|burgundy|red", "colour", "red"),
    (r"barbie-pink|baby pink|blush pink|blush|pink", "colour", "pink"),
    (r"navy", "colour", "navy"),
    (r"cobalt blue|electric blue|cobalt|blue", "colour", "blue"),
    (r"olive green|forest green|bottle-green|sage|hara|olive|green", "colour", "green"),
    (r"crystal-clear|ice-clear|see-through|glass-look|transparent|clear|crystal", "colour", "transparent"),
    (r"black", "colour", "black"),
    (r"brown", "colour", "brown"),
    (r"grey|gray", "colour", "grey"),
    (r"purple|violet|lavender", "colour", "purple"),
    (r"titanium", "material", "titanium"),
    (r"acetate", "material", "acetate"),
    (r"metal|wire", "material", "metal"),
    (r"oversized|xl|big", "size", "oversized"),
    (r"skinny|micro|tiny|narrow|slim", "size", "slim"),
    (r"ultra-light|weightless|featherweight", "weight", "light"),
]
_LEX = [(re.compile(rf"(?<![a-z]){p}(?![a-z])"), s, v) for p, s, v in LEXICON]

# catalogue frame_color -> colour families (a colour can be in two: "Transparent Pink")
COLOUR_FAMILY = [("rose_gold", r"rose gold"), ("tortoise", r"tortoise|demi|havana|amber"),
                 ("transparent", r"transparent|crystal|clear|frost"), ("red", r"red|maroon|wine|cherry|burgundy"),
                 ("pink", r"pink|rose(?! gold)|flamingo|blush|peach"), ("navy", r"navy|midnight"),
                 ("blue", r"blue|sapphire|ocean|turquoise|cobalt"), ("green", r"green|olive|sage|jade|pine"),
                 ("gold", r"(?<!rose )gold"), ("silver", r"silver"), ("gunmetal", r"gunmetal"),
                 ("grey", r"grey|gray|graphite"), ("black", r"black|dark night"), ("brown", r"brown"),
                 ("purple", r"purple|violet|lavender")]
DETAIL_NAME = {"pearl": r"pearl", "chain": r"chain|strap", "embellished": r"studded|rhinestone|diamante|embellish",
               "animal_print": r"leopard|zebra|cheetah|animal", "heart": r"heart", "butterfly": r"butterfly",
               "shield": r"shield|visor|wrap", "goggles": r"goggle|steampunk", "clip_on": r"clip[- ]on",
               "gradient": r"gradient|ombre", "mirror": r"mirror"}
MATERIAL = {"acetate": r"acetate", "metal": r"metal|steel|titanium|aluminium", "titanium": r"titanium"}
SHAPE = {"cat_eye": "Cat Eye", "clubmaster": "Clubmaster", "round": "Round", "square": "Square", "rectangle": "Rectangle",
         "geometric": "Geometric", "aviator": "Aviator", "oval": "Oval"}
RIM = {"rimless": "Rimless", "half_rim": "Half Rim"}
NEG = re.compile(r"dated|retire|so over|over it|out of style|so last|done with")
WANT = re.compile(r"can'?t find|cannot find|where (?:do|can) i (?:buy|get)|need .+ before|lene ka plan|koi suggestions|chahiye|anywhere\?")
TOKEN = re.compile(r"[a-z0-9][a-z0-9'\-]*")


@dataclass
class Mention:
    post_id: str
    phrase: str
    stance: str           # endorse | want | dismiss
    sentence: str


@dataclass
class Theme:
    key: str
    slots: dict
    phrases: Counter = field(default_factory=Counter)
    posts: set = field(default_factory=set)
    stance: Counter = field(default_factory=Counter)
    engagement: int = 0
    evidence: list = field(default_factory=list)


# ------------------------------------------------------------------ text -> mentions -> themes
def on_topic(text: str) -> bool:
    return any(t in EYEWEAR_WORDS for t in TOKEN.findall(text))


def sentences(text: str) -> list[str]:
    text = re.sub(r"#\w+", " ", text.lower())
    return [s.strip() for s in re.split(r"[.!?]+|\s>\s|\bvs\b|\bor\b|,", text) if s.strip()]


def stance_of(sentence: str) -> str:
    if NEG.search(sentence):
        return "dismiss"
    if WANT.search(sentence):
        return "want"
    return "endorse"


def phrases(sentence: str) -> list[str]:
    toks = TOKEN.findall(sentence)
    out = []
    for i, t in enumerate(toks):
        if t not in HEADS:
            continue
        mods = []
        j = i - 1
        while j >= 0 and len(mods) < 3 and toks[j] not in STOP and toks[j] not in HEADS - {"acetate"}:
            mods.insert(0, toks[j])
            j -= 1
        if mods or t not in GENERIC_HEADS:
            out.append(" ".join(mods + [t]))
    return out


def normalise(phrase: str) -> dict:
    """Phrase -> {slot: value}. Empty dict = nothing the catalogue (or a named detail) can express."""
    rest, slots = phrase, {}
    for rx, slot, val in _LEX:
        if rx.search(rest):
            if slot == "detail":
                slots.setdefault("detail", set()).add(val)
            else:
                slots.setdefault(slot, val)
            rest = rx.sub(" ", rest)
    if phrase.split()[-1] in SUN_HEADS:
        slots["type"] = "sunglasses"
    if "detail" in slots:
        slots["detail"] = tuple(sorted(slots["detail"]))
    meaningful = {k for k in slots if k != "type"}
    return slots if meaningful else {}


def theme_key(slots: dict) -> str:
    parts = []
    for k in ("detail", "size", "weight", "colour", "material", "rim", "shape", "type"):
        v = slots.get(k)
        if v:
            parts += [f"{k}={x}" for x in (v if isinstance(v, tuple) else (v,))]
    return "|".join(parts)


def theme_label(slots: dict) -> str:
    words = []
    for k in ("weight", "size", "detail", "colour", "material", "rim", "shape"):
        v = slots.get(k)
        if v:
            words += [str(x).replace("_", " ") for x in (v if isinstance(v, tuple) else (v,))]
    if words == ["chain"]:
        return "Glasses chains"
    words.append("sunglasses" if slots.get("type") == "sunglasses" else "frames")
    s = " ".join(words)
    return s[:1].upper() + s[1:]


def extract(posts: pd.DataFrame, cutoff: pd.Timestamp = CUTOFF) -> tuple[dict[str, Theme], dict]:
    p = posts.copy()
    p["published_at"] = pd.to_datetime(p["published_at"])
    before = p[p["published_at"] < cutoff]
    stats = {"posts_total": int(len(p)), "posts_after_cutoff_ignored": int(len(p) - len(before))}
    themes: dict[str, Theme] = {}
    on = 0
    for r in before.itertuples(index=False):
        text = f"{r.title or ''}. {r.text or ''}"
        if not on_topic(text.lower()):
            continue
        on += 1
        seen_in_post = set()
        for s in sentences(text):
            st = stance_of(s)
            for ph in phrases(s):
                slots = normalise(ph)
                if not slots:
                    continue
                k = theme_key(slots)
                th = themes.setdefault(k, Theme(k, slots))
                th.phrases[ph] += 1
                if (k, st) not in seen_in_post:
                    th.stance[st] += 1
                    seen_in_post.add((k, st))
                if r.post_id not in th.posts:
                    th.posts.add(r.post_id)
                    th.engagement += int((r.likes or 0) + (r.shares or 0) + (r.comments or 0))
                    if len(th.evidence) < 3:
                        th.evidence.append({"post_id": r.post_id, "published_at": str(r.published_at),
                                            "source_type": r.source_type, "excerpt": s[:160], "stance": st})
    stats["posts_on_topic"] = on
    stats["posts_off_topic"] = int(len(before) - on)
    themes, stats["themes_merged"] = merge(themes)
    kept = {k: t for k, t in themes.items() if len(t.posts) >= MIN_POSTS}
    stats["themes_kept"] = len(kept)
    stats["themes_dropped_below_min_posts"] = len(themes) - len(kept)
    return kept, stats


def _absorb(big: Theme, small: Theme) -> None:
    big.phrases.update(small.phrases)
    big.stance.update(small.stance)
    for pid in small.posts - big.posts:
        big.posts.add(pid)
    big.engagement += small.engagement
    big.evidence = (big.evidence + [e for e in small.evidence if e["post_id"] not in {x["post_id"] for x in big.evidence}])[:3]


def merge(themes: dict[str, Theme]) -> tuple[dict[str, Theme], list[list[str]]]:
    """Two narrow merges only (wider ones could join distinct trends):
    1. themes that differ only by 'sunglasses' -> into the one with more posts;
    2. detail-only themes whose detail set contains another's (e.g. embellished+pearl -> pearl) -> into the larger."""
    merged = []
    def size(t): return len(t.posts)
    for k in sorted(themes, key=lambda x: size(themes[x])):
        t = themes.get(k)
        if t is None:
            continue
        twin = theme_key({**t.slots, "type": None} if t.slots.get("type") else {**t.slots, "type": "sunglasses"})
        cands = [twin] if twin in themes and twin != k else []
        if set(t.slots) == {"detail"} or set(t.slots) == {"detail", "type"}:
            mine = set(t.slots["detail"])
            cands += [o for o, ot in themes.items() if o != k and set(ot.slots) - {"type"} == {"detail"}
                      and set(ot.slots["detail"]) < mine]
        cands = [c for c in cands if size(themes[c]) >= size(t)]
        if cands:
            into = max(cands, key=lambda c: size(themes[c]))
            _absorb(themes[into], t)
            merged.append([k, into])
            del themes[k]
    return themes, merged


# ------------------------------------------------------------------ themes -> products
def catalogue_frame(cat: pd.DataFrame) -> pd.DataFrame:
    c = cat.copy()
    c["product_id"] = c["product_id"].astype(str)
    col = c["frame_color"].fillna("").str.lower()
    c["_fam"] = [frozenset(f for f, rx in COLOUR_FAMILY if re.search(rx, x)) for x in col]
    c["_name"] = c["product_name"].fillna("").str.lower()
    c["_mat"] = c["frame_material"].fillna("").str.lower()
    c["launch_date"] = pd.to_datetime(c["launch_date"])
    return c


def match(c: pd.DataFrame, slots: dict) -> pd.Series:
    m = pd.Series(True, index=c.index)
    if "colour" in slots:
        m &= c["_fam"].map(lambda f: slots["colour"] in f)
    if "shape" in slots:
        m &= c["frame_shape"].eq(SHAPE[slots["shape"]])
    if "rim" in slots:
        m &= c["rim_type"].eq(RIM[slots["rim"]])
    if "material" in slots:
        m &= c["_mat"].str.contains(MATERIAL[slots["material"]], regex=True)
    if slots.get("type") == "sunglasses":
        m &= c["classification"].eq("sunglasses")
    if slots.get("size") == "oversized":
        m &= pd.to_numeric(c["lens_width_mm"], errors="coerce") >= OVERSIZED_LENS_MM
    if slots.get("size") == "slim":
        m &= pd.to_numeric(c["lens_height_mm"], errors="coerce") <= SLIM_LENS_HEIGHT_MM
    if slots.get("weight") == "light":
        m &= pd.to_numeric(c["weight_g"], errors="coerce") <= LIGHT_WEIGHT_G
    for d in slots.get("detail", ()):
        m &= c["_name"].str.contains(DETAIL_NAME[d], regex=True)
    return m.fillna(False)


def order_rates(orders: pd.DataFrame, cutoff: pd.Timestamp = CUTOFF) -> tuple[pd.Series, pd.Series]:
    o = orders[orders["ts"] < cutoff]
    r0 = cutoff - pd.Timedelta(days=RECENT_DAYS)
    p0 = r0 - pd.Timedelta(days=PRIOR_DAYS)
    recent = o[o["ts"] >= r0]["product_id"].value_counts()
    prior = o[(o["ts"] >= p0) & (o["ts"] < r0)]["product_id"].value_counts()
    return recent, prior


def price_tier(p: float) -> str:
    for lo, hi, name in PRICE_TIERS:
        if lo <= p <= hi:
            return name
    return "unknown"


def build(posts: pd.DataFrame, catalog: pd.DataFrame, orders: pd.DataFrame, cutoff: pd.Timestamp = CUTOFF) -> dict:
    themes, stats = extract(posts, cutoff)
    c = catalogue_frame(catalog)
    recent, prior = order_rates(orders, cutoff)
    base = (recent.sum() / RECENT_DAYS) / max(prior.sum() / PRIOR_DAYS, 1e-9)
    out, segs = [], []
    for k, t in sorted(themes.items(), key=lambda kv: -len(kv[1].posts)):
        m = match(c, t.slots)
        allp = c[m]
        avail = allp[allp["launch_date"] < cutoff]
        ids = avail["product_id"].tolist()
        sold = (recent.reindex(ids).fillna(0) + prior.reindex(ids).fillna(0)).sort_values(ascending=False, kind="stable")
        top = [i for i in sold.index[:8]]
        rec = int(recent.reindex(ids).fillna(0).sum())
        pri = int(prior.reindex(ids).fillna(0).sum())
        mom = None
        if pri >= 20:
            mom = round(((rec / RECENT_DAYS) / (pri / PRIOR_DAYS)) / base, 3)
        n = len(t.posts)
        dismiss = t.stance["dismiss"] / max(sum(t.stance.values()), 1)
        if allp.empty:
            status = "gap"
        elif mom is None:
            status = "unknown (too few orders)"
        elif mom >= RISING:
            status = "rising"
        elif mom <= FADING or dismiss >= 0.5:
            status = "fading"
        else:
            status = "steady"
        out.append({
            "theme": k, "label": theme_label(t.slots), "slots": {s: list(v) if isinstance(v, tuple) else v for s, v in t.slots.items()},
            "phrases": [p for p, _ in t.phrases.most_common(8)], "n_posts": n, "engagement": t.engagement,
            "stance": dict(t.stance), "dismiss_share": round(dismiss, 3), "evidence": t.evidence,
            "gap": bool(allp.empty), "n_products_available": len(ids),
            "n_products_launching_after_cutoff": int((allp["launch_date"] >= cutoff).sum()),
            "product_ids": ids, "top_products": top, "orders_recent_14d": rec, "orders_prior_28d": pri,
            "momentum_vs_catalogue": mom, "status_estimate": status})
        if len(ids):
            a = avail.assign(_tier=avail["price"].map(price_tier))
            ct = a.groupby(["_tier", "frame_size"]).size()
            for tier in [x[2] for x in PRICE_TIERS]:
                for size in ["Extra Narrow", "Narrow", "Medium", "Wide", "Extra Wide"]:
                    segs.append({"theme": k, "label": theme_label(t.slots), "price_tier": tier, "frame_size": size,
                                 "n_products": int(ct.get((tier, size), 0))})
    stats.update(n_gap_themes=sum(t["gap"] for t in out), cutoff=str(cutoff.date()),
                 catalogue_order_ratio_recent_vs_prior=round(float(base), 3))
    return {"stats": stats, "themes": out, "segments": segs}


# ------------------------------------------------------------------ IO + CLI
def load_inputs(data_dir: str | Path) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    d = Path(data_dir)
    d = d / "public" if (d / "public").is_dir() else d
    posts = pd.read_parquet(d / "trend_posts.parquet")
    cat = pd.read_parquet(d / "catalog.parquet", columns=[
        "product_id", "product_name", "classification", "frame_shape", "rim_type", "frame_material", "frame_color",
        "frame_size", "lens_width_mm", "lens_height_mm", "weight_g", "price", "launch_date", "image_url"])
    orders = pd.read_parquet(d / "events.parquet", columns=["ts", "event_type", "product_id"],
                             filters=[("event_type", "==", "order")])
    orders["product_id"] = orders["product_id"].astype(str)
    return posts, cat, orders


def save(res: dict, out: str | Path) -> dict[str, str]:
    o = Path(out)
    o.mkdir(parents=True, exist_ok=True)
    paths = {k: str(o / n) for k, n in [("themes", "themes.json"), ("mapping", "theme_products.csv"),
                                        ("gaps", "gaps.csv"), ("segments", "gap_segments.csv"), ("summary", "summary.md")]}
    Path(paths["themes"]).write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    pd.DataFrame([{"theme": t["theme"], "label": t["label"], "product_id": p} for t in res["themes"] for p in t["product_ids"]],
                 columns=["theme", "label", "product_id"]).to_csv(paths["mapping"], index=False)
    pd.DataFrame([{k: t[k] for k in ("theme", "label", "n_posts", "engagement", "n_products_launching_after_cutoff")}
                  | {"want_mentions": t["stance"].get("want", 0), "example_post": t["evidence"][0]["post_id"] if t["evidence"] else ""}
                  for t in res["themes"] if t["gap"]],
                 columns=["theme", "label", "n_posts", "engagement", "n_products_launching_after_cutoff", "want_mentions",
                          "example_post"]).to_csv(paths["gaps"], index=False)
    seg = pd.DataFrame(res["segments"], columns=["theme", "label", "price_tier", "frame_size", "n_products"])
    seg.to_csv(paths["segments"], index=False)
    s = res["stats"]
    lines = [f"# Trend themes (as of {s['cutoff']}; estimates, not scored — answer key is hidden)", "",
             f"Posts: {s['posts_total']} total, {s['posts_after_cutoff_ignored']} after cutoff ignored, "
             f"{s['posts_on_topic']} on topic, {s['posts_off_topic']} off topic. Themes: {s['themes_kept']} "
             f"(≥{MIN_POSTS} posts), {s['n_gap_themes']} gaps.", "",
             "| Theme | Posts | Products | Momentum | Status (estimate) |", "|---|---:|---:|---:|---|"]
    for t in res["themes"]:
        lines.append(f"| {t['label']} | {t['n_posts']} | {t['n_products_available']} | "
                     f"{'' if t['momentum_vs_catalogue'] is None else t['momentum_vs_catalogue']} | {t['status_estimate']} |")
    Path(paths["summary"]).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return paths


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m framewise.track2.trends")
    ap.add_argument("--data-dir", default="data/track2")
    ap.add_argument("--out", default="artifacts/track2/trends")
    a = ap.parse_args(argv)
    try:
        posts, cat, orders = load_inputs(a.data_dir)
    except (FileNotFoundError, KeyError, ValueError) as e:
        print(f"data error: {e}", file=sys.stderr)
        return 2
    res = build(posts, cat, orders)
    d = Path(a.data_dir)
    res["source"] = {"catalog": str((d / "public" if (d / "public").is_dir() else d) / "catalog.parquet"),
                     "posts_window": [str(pd.to_datetime(posts["published_at"]).min().date()),
                                      str(pd.to_datetime(posts["published_at"]).max().date())]}
    paths = save(res, a.out)
    print(json.dumps(res["stats"]))
    print("wrote:", ", ".join(paths.values()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
