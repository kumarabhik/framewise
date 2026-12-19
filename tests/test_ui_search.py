"""Streamlit AppTest (no browser): AI search -> results table -> guarded try-on from the search snapshot."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not (ROOT / "data" / "synthetic" / "catalog.csv").exists(), reason="fixture missing")
UI = str(ROOT / "src" / "framewise" / "ui.py")


@pytest.fixture()
def at(tmp_path, monkeypatch):
    AppTest = pytest.importorskip("streamlit.testing.v1").AppTest
    monkeypatch.setenv("FRAMEWISE_SEARCH_BACKEND", "tfidf")
    monkeypatch.setattr(sys, "argv", ["ui", "--db", str(tmp_path / "ui.sqlite3")])
    t = AppTest.from_file(UI, default_timeout=120)
    t.run()
    next(s for s in t.selectbox if s.label == "Synthetic shopper (or guest)").set_value("SYN00001").run()
    next(b for b in t.button if b.label == "Start session").click().run()
    assert not t.exception, t.exception
    return t


def _btn(t, label):
    return next(b for b in t.button if b.label == label)


def test_ai_search_then_guarded_try_on(at):
    next(x for x in at.text_input if x.label == "Describe the frames you want").set_value("gold nahi, 2500 tak").run()
    _btn(at, "AI search").click().run()
    assert not at.exception, at.exception
    assert any("Filters understood" in m.value for m in at.markdown)
    assert any("frame(s) found" in s.value for s in at.success)
    _btn(at, "Propose request").click().run()
    _btn(at, "I confirm this request").click().run()
    assert not at.exception, at.exception
    assert any("pending sandbox" in s.value for s in at.success)


def test_ai_search_unclear_text_asks(at):
    next(x for x in at.text_input if x.label == "Describe the frames you want").set_value("black or brown").run()
    _btn(at, "AI search").click().run()
    assert not at.exception, at.exception
    assert any("Pick one value" in i.value for i in at.info)
    assert not any(b.label == "Propose request" for b in at.button)


def test_forget_my_data_from_sidebar(at):
    _btn(at, "Show what would be deleted").click().run()
    assert any("read-only source dataset" in m.value for m in at.markdown)
    _btn(at, "I confirm: permanently forget my data").click().run()
    assert not at.exception, at.exception
    assert any("Deleted your stored data" in s.value for s in at.success)
    assert any("choose a shopper" in i.value for i in at.info)  # back to step 1, session gone
