import React, { useEffect, useRef, useState } from 'react';
import { Gauge } from 'lucide-react';

const fmt = (n) => {
  const v = Number(n) || 0;
  if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(1)}M`;
  if (v >= 1_000) return `${(v / 1_000).toFixed(1)}k`;
  return String(Math.round(v));
};
// A 270-degree arc open at the bottom, like a speedometer (centre 12,13.5, radius 9).
const ARC = 'M 5.64 19.86 A 9 9 0 1 1 18.36 19.86';
const full = (n) => (Number(n) || 0).toLocaleString();

/**
 * "0 tokens · 417.1k this month" under the composer. Click for the split (in / out), this chat and this month, plus
 * how full the model's context window is. Month figures are the person's own, from /usage/me; null while loading.
 */
export const TokenUse = ({ chat = { input: 0, output: 0 }, month = null, contextWindow = null, dial = false }) => {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  useEffect(() => {
    if (!open) return undefined;
    const out = (e) => { if (ref.current && !ref.current.contains(e.target)) setOpen(false); };
    const esc = (e) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', out);
    document.addEventListener('keydown', esc);
    return () => { document.removeEventListener('mousedown', out); document.removeEventListener('keydown', esc); };
  }, [open]);

  const chatTotal = chat.input + chat.output;
  const monthTotal = month ? month.input + month.output : null;
  // The dial fills with how much of the model's context window this chat has used.
  const pct = contextWindow ? Math.max(0, Math.min(100, Number(contextWindow.percent) || 0)) : 0;
  return (
    <div className="tokuse" ref={ref}>
      {dial ? (
        <button type="button" className={`tokuse-dial${pct >= 80 ? ' is-high' : ''}`} aria-haspopup="dialog" aria-expanded={open}
          aria-label={`Token use: ${full(chatTotal)} in this chat, ${pct}% of the context window`}
          title={`${fmt(chatTotal)} tokens in this chat · ${pct}% of context used`} onClick={() => setOpen((v) => !v)}>
          {/* A speedometer: the arc fills and the needle turns with this chat's share of the context window. */}
          <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true">
            <path d={ARC} className="tokuse-dial-track" pathLength="100" />
            <path d={ARC} className="tokuse-dial-fill" pathLength="100" strokeDasharray="100"
              strokeDashoffset={100 - Math.max(pct, chatTotal > 0 ? 3 : 0)} />
            <g className="tokuse-dial-needle" style={{ transform: `rotate(${-135 + 2.7 * pct}deg)` }}>
              <line x1="12" y1="13.5" x2="12" y2="7" />
            </g>
            <circle cx="12" cy="13.5" r="1.8" className="tokuse-dial-hub" />
          </svg>
        </button>
      ) : (
        <button type="button" className="tokuse-btn" aria-haspopup="dialog" aria-expanded={open}
          aria-label={`Token use: ${full(chatTotal)} in this chat`} onClick={() => setOpen((v) => !v)}>
          <Gauge size={13} aria-hidden="true" />
          <b>{fmt(chatTotal)}</b> tokens
          {monthTotal != null && <span className="tokuse-month">· {fmt(monthTotal)} this month</span>}
        </button>
      )}
      {open && (
        <div className="tokuse-pop" role="dialog" aria-label="Token use">
          <table className="tokuse-table">
            <thead><tr><th><span className="sr-only">Period</span></th><th>Input</th><th>Output</th><th>Total</th></tr></thead>
            <tbody>
              {[['This chat', chat], ['Today', month?.today], ['This month', month]].filter(([, v]) => v).map(([label, v]) => (
                <tr key={label}>
                  <td>{label}</td>
                  <td title={full(v.input)}>{fmt(v.input)}</td>
                  <td title={full(v.output)}>{fmt(v.output)}</td>
                  <td title={full(v.input + v.output)}>{fmt(v.input + v.output)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="tokuse-note">Estimated. Incognito chats count towards usage.</p>
        </div>
      )}
    </div>
  );
};
