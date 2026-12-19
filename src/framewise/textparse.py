"""Deterministic English/Hinglish style-text parser: the no-LLM fallback for the Bedrock planner.

Produces the SAME typed IntentPlan as planner.py and is checked by the SAME validate_plan, so the
controller treats both paths identically. Never writes, never reads Rx, never invents numbers:
a budget is taken only from a number literally present with a cap cue (tak/under/upto/max/...).
"""
from __future__ import annotations

import re
from typing import Optional

from framewise.planner import Budget, Constraint, IntentPlan, screen_input, stated_amounts

# Negation scope (QA search-eval finding): prefix cues negate values AFTER them ("no gold", "nothing red"),
# Hinglish postfix cues negate values BEFORE them ("gold nahi"); "bina" goes either way -> ASK if values on both sides.
NEG_PREFIX = {"no", "not", "avoid", "without", "dont", "don't", "never", "except", "nothing", "none", "hate", "skip"}
NEG_POSTFIX = {"nahi", "nahin", "nai", "mat"}
NEG_EITHER = {"bina"}
NEGATION = NEG_PREFIX | NEG_POSTFIX | NEG_EITHER
BUDGET_CUES = re.compile(r"(tak|under|upto|up to|max|below|within|se kam|ke andar|less than|<=?)", re.IGNORECASE)
# Hinglish / common synonyms -> canonical catalogue tokens (versioned with norm-v1 vocabulary)
SYNONYMS = {
    "kaala": "black", "kala": "black", "kaali": "black", "sunehra": "gold", "golden": "gold", "sona": "gold",
    "chandi": "silver", "laal": "red", "lal": "red", "safed": "white", "neela": "blue", "nila": "blue",
    "hara": "green", "bhura": "brown", "gulabi": "pink", "gray": "grey", "transparent": "transparent",
    "gol": "round", "chaukor": "square", "cateye": "cat_eye", "cat-eye": "cat_eye", "cat eye": "cat_eye",
    "rimless": "rimless", "half rim": "half_rim", "half-rim": "half_rim", "full rim": "full_rim",
    "full-rim": "full_rim", "plastic": "acetate",
}
CLAUSE_SPLIT = re.compile(r"[,;.]|\bbut\b|\blekin\b|\bpar\b|\baur\b|\band\b", re.IGNORECASE)


def _tokens(clause: str) -> list[str]:
    c = clause.lower()
    for k in sorted(SYNONYMS, key=len, reverse=True):
        if " " in k or "-" in k:
            c = c.replace(k, SYNONYMS[k])
    return [SYNONYMS.get(t, t) for t in re.findall(r"[a-z_']+", c)]


def _negated_positions(toks: list[str], positions: list[int], notes: list[str]) -> set[int]:
    """Which value positions a negation cue in this clause covers (see NEG_* above)."""
    neg: set[int] = set()
    for j, t in enumerate(toks):
        before = {p for p in positions if p < j}
        after = {p for p in positions if p > j}
        if t in NEG_PREFIX:
            neg |= after
        elif t in NEG_POSTFIX:
            neg |= before
        elif t in NEG_EITHER:
            if before and after:
                notes.append("NEGATION_SCOPE_UNCLEAR")
            neg |= before | after
    return neg


# Properties the catalogue cannot verify: never silently dropped -> ASK so the shopper knows they are ignored.
UNSUPPORTED_WORDS = {"lightweight", "comfortable", "comfort", "durable", "premium", "branded", "trendy",
                     "stylish", "flexible", "halka", "mazboot"}


def parse_style_text(text: str, vocab: dict[str, set[str]]) -> tuple[Optional[IntentPlan], list[str]]:
    """Return (plan, notes). plan is None when the input is refused (private data / empty / too long)."""
    screen = screen_input(text)
    if not screen.allowed:
        return None, screen.reasons
    # canonical value -> attribute (first match wins; ambiguity across attributes -> ASK)
    lookup: dict[str, set[str]] = {}
    for attr, vals in vocab.items():
        for v in vals:
            lookup.setdefault(v, set()).add(attr)
            if "_" in v:
                lookup.setdefault(v.replace("_", ""), set()).add(attr)
    constraints: list[Constraint] = []
    notes: list[str] = [f"UNSUPPORTED_PROPERTY:{w}" for w in sorted(UNSUPPORTED_WORDS & set(_tokens(text)))]
    for clause in CLAUSE_SPLIT.split(text):
        toks = _tokens(clause)
        if not toks:
            continue
        found: list[tuple[int, str, str]] = []  # (position, attribute, value)
        for i, t in enumerate(toks):
            joined = t if t in lookup else (f"{t}_{toks[i + 1]}" if i + 1 < len(toks) else "")
            key = t if t in lookup else (joined if joined in lookup else None)
            if not key:
                continue
            attrs = lookup[key]
            if len(attrs) > 1:
                notes.append(f"AMBIGUOUS_ATTRIBUTE:{key}")
                continue
            found.append((i, next(iter(attrs)), key))
        negated = _negated_positions(toks, [pos for pos, _, _ in found], notes)
        for pos, attr, key in found:
            # planner schema forbids "_" in values: plan uses spaces, controller maps back to catalogue tokens
            constraints.append(Constraint(kind="exclude" if pos in negated else "prefer", attribute=attr,
                                          value=key.replace("_", " ")))
    budget = None
    amounts = stated_amounts(text)
    if amounts:
        if BUDGET_CUES.search(text) or "₹" in text or re.search(r"\b(rs|inr|rupees?)\b", text, re.I):
            budget = Budget(max_amount=max(amounts) if len(set(amounts)) == 1 else amounts[-1])
            if len(set(amounts)) > 1:
                notes.append("MULTIPLE_NUMBERS")
        else:
            notes.append("NUMBER_WITHOUT_BUDGET_CUE")
    # de-duplicate while preserving order
    seen, uniq = set(), []
    for c in constraints:
        k = (c.kind, c.attribute, c.value)
        if k not in seen:
            seen.add(k)
            uniq.append(c)
    # Locks are single-valued: "black ya brown" (OR intent) must never become two competing locks
    preferred: dict[str, set[str]] = {}
    for c in uniq:
        if c.kind == "prefer":
            preferred.setdefault(c.attribute, set()).add(c.value)
    for attr, vals in preferred.items():
        if len(vals) > 1:
            notes.append(f"MULTIPLE_PREFERRED_VALUES:{attr}")
    status = "OK" if (uniq or budget) and not notes else "ASK"
    skills = (["update_preferences", "recommend_frames"] if (uniq or budget) else [])
    q = None if status == "OK" else "Could you confirm exactly which colours/shapes to avoid and your maximum budget in ₹?"
    return IntentPlan(status=status, constraints=uniq, budget=budget, skills=skills, question=q), notes
