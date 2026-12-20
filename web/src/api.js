// Thin client for the Framewise API. The browser never decides eligibility or approves writes:
// every change goes through a guarded skill and the response (OK / ASK / BLOCK / REVIEW) is shown as-is.

let actor = null;
export const setActor = (a) => { actor = a; };

async function call(method, path, body) {
  const res = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json", ...(actor ? { "X-Actor": actor } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) {
    return { status: "ERROR", reasons: [json.detail ? JSON.stringify(json.detail) : `HTTP_${res.status}`], data: {}, frames: {} };
  }
  return json;
}

export const api = {
  meta: () => call("GET", "/api/meta"),
  shoppers: () => call("GET", "/api/shoppers?limit=24"),
  popular: (band, skip = 0) => call("GET", `/api/popular?skip=${skip}${band ? `&band=${encodeURIComponent(band)}` : ""}`),
  frame: (id) => call("GET", `/api/frames/${encodeURIComponent(id)}`),
  createSession: (shopper_id) => call("POST", "/api/session", { shopper_id }),
  session: (sid) => call("GET", `/api/session/${sid}`),
  pref: (sid, op, expected_revision) =>
    call("POST", `/api/session/${sid}/preferences`, { op, expected_revision, confirmed: true }),
  recommend: (sid) => call("POST", `/api/session/${sid}/recommend`),
  relaxations: (sid) => call("GET", `/api/session/${sid}/relaxations`),
  variety: (sid, lam = 0.8) => call("POST", `/api/session/${sid}/variety?lam=${lam}`),
  search: (sid, text) => call("POST", `/api/session/${sid}/search`, { text }),
  interpret: (sid, text) => call("POST", `/api/session/${sid}/interpret`, { text }),
  alternatives: (sid, original_id, locks) => call("POST", `/api/session/${sid}/alternatives`, { original_id, locks }),
  propose: (sid, body) => call("POST", `/api/session/${sid}/try-on/propose`, body),
  confirm: (sid, body) => call("POST", `/api/session/${sid}/try-on/confirm`, body),
  handoffCreate: (sid, body) => call("POST", `/api/session/${sid}/handoff`, body),
  handoffStatus: (hid) => call("GET", `/api/handoff/${hid}`),
  handoffRevoke: (hid) => call("POST", `/api/handoff/${hid}/revoke`),
  storeRedeem: (code) => call("POST", "/api/store/redeem", { code }),
  storeObserve: (hid, body) => call("POST", `/api/store/handoff/${hid}/observe`, body),
  trends: () => call("GET", "/api/trends"),
  trace: (id) => call("GET", `/api/trace/${id}`),
};

export const pretty = (v) => (v == null ? "—" : String(v).replace(/_/g, " "));
export const inr = (v) => (v == null ? "price unknown" : `₹${Math.round(v).toLocaleString("en-IN")}`);
