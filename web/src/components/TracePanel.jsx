import { useState } from "react";
import { api, pretty } from "../api";
import Icon from "./Icon";

// Every skill call made from this page, with its measured step timings and guard/verifier evidence
// as recorded by the server (no IDs, inputs or outputs are returned).
export default function TracePanel({ traces, onClose }) {
  const [open, setOpen] = useState({});
  async function expand(id) {
    if (open[id]) return setOpen((o) => ({ ...o, [id]: null }));
    const steps = await api.trace(id);
    setOpen((o) => ({ ...o, [id]: Array.isArray(steps) ? steps : [] }));
  }
  return (
    <div className="drawer" role="dialog" aria-label="Activity">
      <div className="row between"><h2>Activity</h2><button className="icon-btn" aria-label="Close activity" onClick={onClose}><Icon name="close" /></button></div>
      <p className="muted tiny">Each action below ran through a typed skill. Writes pass an independent guard (ALLOW / BLOCK / REVIEW); lists pass an independent verifier.</p>
      {traces.length === 0 && <p className="muted">Nothing yet.</p>}
      {traces.map((t) => (
        <div key={t.trace_id} className="trace">
          <button className="trace-head" onClick={() => expand(t.trace_id)} aria-expanded={!!open[t.trace_id]}
            aria-label={`${t.label}, ${t.status}, ${t.at.toLocaleTimeString()}. Show steps`}>
            <span className={`badge ${t.status}`}>{t.status}</span>
            <span>{t.label}</span>
            <span className="muted tiny">{t.at.toLocaleTimeString()}</span>
          </button>
          {t.reasons?.length > 0 && <div className="tiny muted">{t.reasons.map(pretty).join(" · ")}</div>}
          {open[t.trace_id] && (
            <table className="steps">
              <tbody>
                {open[t.trace_id].map((s, i) => (
                  <tr key={i}>
                    <td>{pretty(s.skill)}</td>
                    <td><span className={`badge ${s.status}`}>{s.status}</span></td>
                    <td className="num">{s.elapsed_ms} ms</td>
                    <td className="tiny">
                      {s.guard?.decision && <>guard {s.guard.decision}{s.guard.reasons?.length ? `: ${s.guard.reasons.join(", ")}` : ""} </>}
                      {s.verifier && "passed" in s.verifier && <>verifier {s.verifier.passed ? "passed" : `failed: ${(s.verifier.failures || []).join(", ")}`}</>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      ))}
    </div>
  );
}
