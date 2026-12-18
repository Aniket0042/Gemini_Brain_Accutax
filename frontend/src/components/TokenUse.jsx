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
          <div className="tokuse-row"><span>This chat</span><b>{full(chatTotal)}</b></div>
          <div className="tokuse-sub"><span>In {full(chat.input)}</span><span>Out {full(chat.output)}</span></div>
          {month && (
            <>
              <div className="tokuse-row"><span>This month</span><b>{full(monthTotal)}</b></div>
              <div className="tokuse-sub"><span>In {full(month.input)}</span><span>Out {full(month.output)}</span></div>
            </>
          )}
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
