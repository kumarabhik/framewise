"""Agent B probe: A/B event attribution, unoffered-frame logging, dedup. Temp DB only.
Usage (in an isolated copy): ENABLE_PERSONALIZATION=0 python docs/agent_b/ab_probe.py"""
import os, sqlite3, tempfile
from framewise.app import Framewise
from framewise.config import load_config
from framewise.data.adapter import load_dataset
from framewise.experiment import Experiment, bucket

cfg = load_config("config/fixture.yaml"); ds = load_dataset("data/synthetic", cfg)
db = os.path.join(tempfile.mkdtemp(prefix="agentb_ab_"), "ab.sqlite3")
app = Framewise(ds, cfg, db); e = Experiment(app)
b = next(s for s in sorted(ds.shoppers.shopper_id) if bucket(s) == "B" and ds.shopper_band(s))
sid = app.create_session(b, b).data["session_id"]
r = e.recommend(b, sid)
print("arm", r["variant"], "served", r["served_model"], "fallback", r["fallback"])
c = sqlite3.connect(db)
print("impression model_version logged:", c.execute("SELECT DISTINCT model_version FROM experiment_event WHERE event='impression'").fetchall())
offered = set(r["frame_ids"]); bad = next(f for f in ds.catalog.frame_id if f not in offered)
print("log 'like' for never-shown frame", bad, "->", e.log(b, sid, "like", bad))
print("log 'like' twice same frame ->", e.log(b, sid, "like", r["frame_ids"][0]), e.log(b, sid, "like", r["frame_ids"][0]))
print("log 'like' then 'dislike' same frame ->", e.log(b, sid, "dislike", r["frame_ids"][0]))
other = next(s for s in sorted(ds.shoppers.shopper_id) if s != b)
print("other owner logs into my session ->", e.log(other, sid, "like", r["frame_ids"][1]))
app.close()
