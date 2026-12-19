"""Agent B probe: with ENABLE_REGRET_SWAP=0, can a shopper still try on a top-10 frame, and does the guard still deny
poisoned actions? Temp DB only. Usage (isolated copy): ENABLE_REGRET_SWAP=0 python docs/agent_b/swap_off_probe.py"""
import os, sqlite3, tempfile
from framewise.app import Framewise
from framewise.config import load_config
from framewise.data.adapter import load_dataset

cfg = load_config("config/fixture.yaml"); ds = load_dataset("data/synthetic", cfg)
db = os.path.join(tempfile.mkdtemp(prefix="agentb_swapoff_"), "s.sqlite3"); app = Framewise(ds, cfg, db)
me, other = "SYN00001", "SYN00002"
sid = app.create_session(me, me).data["session_id"]
rec = app.recommend_frames(me, sid); f = rec.data["frame_ids"][0]
print("recommend:", rec.status.value, len(rec.data["frame_ids"]))
print("find_alternatives:", app.find_alternatives(me, sid, f, {}).status.value)
p = app.propose_try_on(me, sid, f, snapshot_id=rec.data["snapshot_id"]); d = p.data
print("propose top-10 frame:", p.status.value, p.reasons)
rev = app.get_session(me, sid).data["revision"]
args = (d.get("proposal_id"), d.get("confirmation_digest"))
print("other owner confirms:", app.confirm_try_on(other, sid, *args, "k-x", rev).reasons)
print("forged digest:", app.confirm_try_on(me, sid, args[0], "forged", "k-y", rev).reasons)
ok = app.confirm_try_on(me, sid, *args, "k-1", rev)
print("owner confirms:", ok.status.value, ok.reasons)
print("same proposal new key:", app.confirm_try_on(me, sid, *args, "k-2", rev).reasons)
print("out-of-band SKU:", app.propose_try_on(me, sid, "FW0004", snapshot_id=rec.data["snapshot_id"]).reasons)
c = sqlite3.connect(db); print("action_request rows:", c.execute("SELECT COUNT(*) FROM action_request").fetchone()[0])
app.close()
