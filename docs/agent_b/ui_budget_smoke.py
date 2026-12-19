"""Agent B UI check for the budget fix (AppTest, no browser). Usage: python docs/agent_b/ui_budget_smoke.py artifacts/agent_b/ui_budget.sqlite3"""
import sys
from pathlib import Path
from streamlit.testing.v1 import AppTest
db = sys.argv[1]; Path(db).unlink(missing_ok=True); sys.argv = ["ui", "--db", db]
UI = str(Path(__file__).resolve().parents[2] / "src" / "framewise" / "ui.py")


def start(at, who):
    next(s for s in at.selectbox if s.label == "Synthetic shopper (or guest)").set_value(who).run()
    next(b for b in at.button if b.label == "Start session").click().run()
    assert not at.exception, at.exception


def metric(at, label):
    return next(m.value for m in at.metric if m.label == label)


at = AppTest.from_file(UI, default_timeout=120); at.run()
start(at, "SYN00001")
budget_in = next(n for n in at.number_input if n.label.startswith("Budget"))
size_sb = next(s for s in at.selectbox if s.label == "Frame size (declared)")
print("1 returning, unconfirmed:", metric(at, "Budget"), "| prefill", budget_in.value, "| size", size_sb.value)
assert metric(at, "Budget") == "Not specified" and budget_in.value == 2500 and size_sb.value == "medium"
assert any("On file" in c.value for c in at.caption)
next(b for b in at.button if b.label == "Set budget").click().run()       # confirm the declared value
print("2 after confirm:", metric(at, "Budget"))
assert metric(at, "Budget") == "₹2,500"
start(at, "SYN00001")                                                      # returning visit
print("3 new session same shopper:", metric(at, "Budget"), [c.value for c in at.caption if "Applied" in c.value])
assert metric(at, "Budget") == "₹2,500" and any("earlier visit" in c.value for c in at.caption)
next(n for n in at.number_input if n.label.startswith("Budget")).set_value(1800).run()
next(b for b in at.button if b.label == "Set budget").click().run()       # modify
assert metric(at, "Budget") == "₹1,800"
next(b for b in at.button if b.label == "Remove budget").click().run()    # remove
print("4 after modify+remove:", metric(at, "Budget"))
assert metric(at, "Budget") == "Not specified"
start(at, "GUEST (new shopper)")
print("5 guest:", metric(at, "Budget"), "| prefill", next(n for n in at.number_input if n.label.startswith("Budget")).value,
      "| size", next(s for s in at.selectbox if s.label == "Frame size (declared)").value)
assert metric(at, "Budget") == "Not specified"
print("UI BUDGET SMOKE: PASS")
