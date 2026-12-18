import React, { useEffect, useRef, useState } from 'react';
import { Gauge } from 'lucide-react';

const fmt = (n) => {
  const v = Number(n) || 0;
  if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(1)}M`;
  if (v >= 1_000) return `${(v / 1_000).toFixed(1)}k`;
  return String(Math.round(v));
};
const full = (n) => (Number(n) || 0).toLocaleString();

/**
 * "0 tokens · 417.1k this month" under the composer. Click for the split (in / out), this chat and this month, plus
 * how full the model's context window is. Month figures are the person's own, from /usage/me; null while loading.
 */
export const TokenUse = ({ chat = { input: 0, output: 0 }, month = null, contextWindow = null }) => {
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
  const pct = contextWindow ? Math.max(0, Math.min(100, Number(contextWindow.percent) || 0)) : null;
  return (
    <div className="tokuse" ref={ref}>
      <button type="button" className="tokuse-btn" aria-haspopup="dialog" aria-expanded={open}
        aria-label={`Token use: ${full(chatTotal)} in this chat`} onClick={() => setOpen((v) => !v)}>
        <Gauge size={13} aria-hidden="true" />
        <b>{fmt(chatTotal)}</b> tokens
        {monthTotal != null && <span className="tokuse-month">· {fmt(monthTotal)} this month</span>}
      </button>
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
          {pct != null && (
            <>
              <div className="tokuse-row"><span>Context window</span><b>{fmt(contextWindow.used)} / {fmt(contextWindow.limit)} ({pct}%)</b></div>
              <div className="tokuse-track"><div style={{ width: `${pct}%` }} /></div>
            </>
          )}
        </div>
      )}
    </div>
  );
};
