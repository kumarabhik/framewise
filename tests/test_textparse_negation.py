"""Negation scope in the deterministic style parser (found by the AI-search eval, 2026-12-19)."""
from __future__ import annotations

import pytest

from framewise.textparse import parse_style_text

VOCAB = {"shape": {"round", "oval", "cat_eye", "aviator"}, "colour": {"gold", "red", "black", "brown"},
         "material": {"metal", "acetate"}, "frame_type": {"rimless", "half_rim"}}


def _ops(text):
    plan, notes = parse_style_text(text, VOCAB)
    return {(c.kind, c.value) for c in plan.constraints}, notes


@pytest.mark.parametrize("text,expected", [
    ("oval frames, nothing red", {("prefer", "oval"), ("exclude", "red")}),        # was: lock red (inverted)
    ("metal round glasses no gold", {("prefer", "metal"), ("prefer", "round"), ("exclude", "gold")}),  # was: excl all
    ("gold nahi, 2500 tak", {("exclude", "gold")}),
    ("gold nahi black chahiye", {("exclude", "gold"), ("prefer", "black")}),
    ("no black", {("exclude", "black")}),
    ("don't want gold", {("exclude", "gold")}),
    ("gold ke bina", {("exclude", "gold")}),
    ("not round", {("exclude", "round")}),
])
def test_negation_scope(text, expected):
    ops, _ = _ops(text)
    assert ops == expected


def test_bina_with_values_on_both_sides_asks():
    _, notes = _ops("black bina gold")
    assert "NEGATION_SCOPE_UNCLEAR" in notes


def test_negated_value_never_becomes_a_preference():
    for text in ("nothing red", "no gold please", "avoid black", "red nahi"):
        ops, _ = _ops(text)
        assert all(k == "exclude" for k, _ in ops), text
