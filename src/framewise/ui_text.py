"""Plain-language text for the shopper UI: reason codes, filter funnel explanation, data dictionary.
Presentation only: nothing here decides eligibility, ranking or guard outcomes."""
from __future__ import annotations

from typing import Any

REASONS = {
    "NO_MATCH": "No alternative passed every check.",
    "NO_VERIFIED_ALTERNATIVE_UNDER_EXACT_LOCKS": "No other frame matched all the features you locked.",
    "NO_CANDIDATE_LOWER_PRICE_OR_CLOSER_WIDTH": "No frame was cheaper than your pick, and no preferred width was set to compare against.",
    "NO_VERIFIED_OPTICAL_ALTERNATIVE": "No frame passed the illustrative lens-geometry comparison.",
    "CYLINDER_METHOD_NOT_APPROVED": "Your prescription has cylinder power. We have no approved method for it, so the lens comparison was skipped.",
    "UNSUPPORTED_MIXED_SIGN": "Your prescription mixes plus and minus powers. That isn't supported, so the lens comparison was skipped.",
    "UNSUPPORTED_PLUS": "Plus (reading) powers aren't supported for the lens comparison.",
    "CYL_MISSING_AXIS": "The prescription has a cylinder value but no axis. Please check it with your optician.",
    "CONFLICTING_RX_VALUES": "The prescription values conflict, so we can't use them.",
    "MISSING_SPH": "The prescription has no sphere value.",
    "MISSING_PD": "The pupillary distance (PD) is missing.",
    "SIZE_BAND_UNKNOWN": "We don't know your frame size yet. Please set it in step 2.",
    "NO_ELIGIBLE_ITEMS": "No frames match your size and filters.",
    "STALE_REVISION": "Your preferences changed after this was prepared. Refresh and try again.",
    "STALE_SNAPSHOT": "These recommendations are out of date. Press Recommend again.",
    "SKU_NOT_OFFERED": "That frame wasn't offered to you in this session.",
    "OUT_OF_BAND": "That frame isn't in your frame size.",
    "ORIGINAL_OUT_OF_BAND": "Your chosen frame isn't in your frame size.",
    "PROPOSAL_ALREADY_CONSUMED": "This request was already confirmed.",
    "PROPOSAL_EXPIRED": "This request expired. Please propose it again.",
    "LOCK_CONFLICTS_WITH_EXCLUSION": "A locked feature is also on your exclude list.",
    "PROMPT_INJECTION_MARKER": "That text looked like instructions to the system, so it was ignored. Please describe your style instead.",
    "LOCAL_ONLY_UNSAFE_FOR_PROVIDER": "Your text may contain personal details, so it was read only on this device (no AI call).",
    "PENDING_SANDBOX": "Request recorded as pending (demo sandbox only: no real store booking).",
    "LOWER_PRICE_SAME_LOCKS_FALLBACK": "A cheaper frame with the same locked features.",
    "CLOSER_PREFERRED_WIDTH_WITHIN_BAND": "A frame closer to your preferred width, still in your size.",
    "OPTICAL_ILLUSTRATIVE_MATCH": "A similar-style frame with an illustrative lens-geometry comparison.",
    "LOCKS_NOT_RELAXED": "Your locked features were never relaxed.",
    "BINOCULAR_PD_SYMMETRY_ASSUMED": "Your PD was split equally between both eyes (an assumption).",
    "BUDGET_CONFIRMED_THIS_SESSION": "you confirmed it in this session",
    "MODEL_ASKED": "We couldn't turn your words into exact filters.",
    "UNSUPPORTED_PROPERTY": "We have no data for one of your words, so it was not used.",
    "MULTIPLE_PREFERRED_VALUES": "You named more than one value for the same feature.",
    "CONTRADICTORY_CONSTRAINTS": "Your text asks for and against the same thing.",
    "NEGATION_SCOPE_UNCLEAR": "We couldn't tell which words 'bina' applies to.",
    "QUERY_CONFLICTS_WITH_SAVED_LOCK": "Your search conflicts with a feature you locked earlier.",
    "QUERY_CONFLICTS_WITH_SAVED_EXCLUSION": "Your search asks for something you excluded earlier.",
    "QUERY_EXCLUDES_SAVED_LOCK": "Your search excludes a feature you locked earlier.",
    "NO_ELIGIBLE_ITEMS_FOR_QUERY_AND_SAVED_FILTERS": "No frame in your size matches both this search and your saved filters.",
    "EMPTY_QUERY": "Type a few words about the frames you want.",
    "FEATURE_DISABLED": "This feature is switched off.",
    "NOTHING_STORED": "There is nothing stored for you.",
    "STALE_SCOPE": "Your data changed since you looked. Press 'Show what would be deleted' again.",
    "PROPOSAL_ALREADY_CONSUMED": "This request was already carried out.",
    "BUDGET_CONFIRMED_PREVIOUS_SESSION": "you confirmed it in an earlier visit; change or remove it any time",
    "BUDGET_DECLARED_UNCONFIRMED": "This budget is on your record but is not applied until you press Set budget.",
    "BUDGET_SUGGESTED_SOFT": "This is only a suggestion from your earlier purchases (listed prices); nothing is filtered unless you set it.",
    "INVALID_BUDGET": "The budget must be a positive amount in ₹.",
}


def plain(code: str) -> str:
    base = code.split(":")[0]
    return REASONS.get(base, code.replace("_", " ").capitalize())


FUNNEL_STEPS = [
    ("same_band_other_sku", "other frames in your size"),
    ("after_locks", "match every feature you locked"),
    ("after_exclusions", "after removing the things you excluded"),
    ("after_budget", "within your budget"),
    ("after_style_floor", "similar enough in style (score ≥ 0.75)"),
]


def explain_no_match(d: dict[str, Any], budget: Any, preferred_width: Any) -> list[str]:
    """Turn the filter funnel and fallback rules into sentences. Uses only the numbers the engine returned."""
    f = d.get("funnel") or {}
    lines = [f"**{f.get(k, 0)}** {label}" for k, label in FUNNEL_STEPS if k in f]
    why: list[str] = []
    last = f.get("after_style_floor", 0)
    if last == 0:
        empty = next((label for k, label in FUNNEL_STEPS if f.get(k, 1) == 0), None)
        if empty:
            why.append(f"No frames were left at the step: *{empty}*.")
    else:
        why.append(f"{last} frame(s) passed every filter. An alternative also has to pass one of these rules:")
        why.append("• **Lens comparison**: needs a supported prescription. "
                   + ("Yours was skipped: " + "; ".join(plain(r) for r in d.get("optical_abstain_reasons") or [])
                      if d.get("optical_abstain_reasons") else "No frame qualified."))
        why.append(f"• **Cheaper option**: must cost less than your pick (₹{float(d.get('original_price') or 0):,.0f}). None did.")
        why.append("• **Closer width**: " + ("no frame was closer to your preferred width."
                   if preferred_width else "this rule only runs if you set a preferred width (step 2). You haven't set one."))
    tips = []
    if budget:
        tips.append(f"raise your budget (now ₹{float(budget):,.0f})")
    if not preferred_width:
        tips.append("set a preferred frame width")
    tips += ["lock fewer features", "pick a pricier frame as your favourite"]
    why.append("**Try:** " + ", or ".join(tips) + ".")
    return lines + [""] + why


DATA_DICTIONARY = {
    "Catalogue (catalog.csv): one row per frame": {
        "frame_id": "Unique frame SKU, e.g. FW0415. This is the only ID the engine recommends.",
        "family_id": "Groups colour variants of the same design (DEMO* rows are labelled demo frames).",
        "frame_name": "Display name.",
        "shape": "Frame shape (rectangle, round, cat_eye, aviator, geometric …). Lockable.",
        "colour": "Main colour. Lockable and excludable.",
        "material": "acetate, metal, TR90, titanium … Lockable.",
        "frame_type": "full_rim, half_rim or rimless. Lockable.",
        "frame_width_mm": "Total front width in mm. Used for the 'closer width' fallback.",
        "lens_width_mm": "Width of one lens ('A'). Used for the illustrative lens comparison.",
        "bridge_mm": "Gap between the lenses ('DBL').",
        "temple_length_mm": "Arm length. Shown for information only.",
        "size_band": "small / medium / large. A hard filter: you only see frames in your band.",
        "price_inr": "Frame-only price in ₹ (lenses not included). Your budget applies to this.",
        "price_basis": "What the price covers (frame_only).",
        "source": "'synthetic' means generated test data, not real Lenskart data.",
    },
    "Shoppers (shoppers.csv): one row per synthetic shopper": {
        "shopper_id": "Synthetic ID, e.g. SYN00017.",
        "face_size": "small / medium / large. Default frame size if you don't declare one.",
        "face_width_mm": "Approximate face width in mm.",
        "sph_od / sph_os": "Sphere power, right eye (OD) / left eye (OS). Minus = short-sighted, plus = long-sighted.",
        "cyl_od / cyl_os": "Cylinder power (astigmatism). If non-zero, the lens comparison abstains (no approved method).",
        "axis_od / axis_os": "Cylinder axis, 1–180°. Required when cylinder is set.",
        "pd_binocular_mm": "Pupillary distance: the distance between your pupils.",
        "pd_od_mm / pd_os_mm": "Single-eye PDs.",
        "lens_index": "Lens material index (1.5, 1.6 …). The same index is assumed for both frames being compared.",
        "budget_inr": "The shopper's declared budget on record. Shown and pre-filled, but applied only after the shopper confirms it.",
        "source": "'synthetic'.",
    },
    "Purchases (purchases.csv): one row per past purchase": {
        "purchase_id": "Unique purchase row.",
        "shopper_id / frame_id": "Who bought which frame.",
        "purchased_at": "Time of purchase (UTC). Popularity uses only purchases before the moment of the request.",
        "purchase_price_inr": "Price paid.",
        "size_band_match": "Whether the frame was in the shopper's size band.",
        "split": "train / validation / test. Fixed in advance. Test rows are used only for the one final evaluation.",
        "source": "'synthetic'.",
    },
    "Shopper tasks (shopper_tasks.csv): labelled eval cases": {
        "task_id / action": "Name of the scripted case and what it exercises (top10, swap, try-on …).",
        "input_override": "Dirty or unusual input injected for the case.",
        "expected": "Expected outcome the eval checks against.",
    },
}
