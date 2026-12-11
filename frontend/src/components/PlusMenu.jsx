import React, { useEffect, useRef, useState } from 'react';
import { Plus, Paperclip, Plug, ChevronRight, ArrowUpRight, CheckCircle2 } from 'lucide-react';

// The composer's "+" button, like Claude's: a small menu with "Add files or photos" and "Connectors". Hovering
// (or tapping) Connectors opens a side list of the stores with their state; "Manage connectors" opens the full
// Connectors page. `connectors` is [{ key, name, Logo, connected }]; onOpenConnectors(key?) opens the page, on a
// connector's own page when a key is given. Both parts are optional: without files or without connectors the
// menu shows only what exists.
export const PlusMenu = ({ canAttach = false, onAttach, connectors = [], onOpenConnectors, style, hint = '' }) => {
  const [open, setOpen] = useState(false);
  const [fly, setFly] = useState(false);
  const box = useRef(null);
  const closeTimer = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    const onDown = (e) => { if (box.current && !box.current.contains(e.target)) { setOpen(false); setFly(false); } };
    const onKey = (e) => { if (e.key === 'Escape') { setOpen(false); setFly(false); } };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => { document.removeEventListener('mousedown', onDown); document.removeEventListener('keydown', onKey); };
  }, [open]);

  const hasConnectors = connectors.length > 0 && !!onOpenConnectors;
  if (!canAttach && !hasConnectors) return null;
  const connectedCount = connectors.filter((c) => c.connected).length;

  const enter = () => { clearTimeout(closeTimer.current); setFly(true); };
  const leave = () => { closeTimer.current = setTimeout(() => setFly(false), 180); };
  const done = () => { setOpen(false); setFly(false); };

  return (
    <div className="pm-wrap" ref={box} style={style}>
      <button type="button" style={btn} title={hint || 'Add files, connectors'} aria-label="Add files, connectors"
        aria-haspopup="menu" aria-expanded={open} onClick={() => { setOpen((v) => !v); setFly(false); }}>
        <Plus size={19} color="var(--ink-soft)" />
      </button>
      {open && (
        <div className="pm-menu" role="menu">
          {canAttach && (
            <button type="button" role="menuitem" className="pm-item" onClick={() => { done(); onAttach?.(); }}
              onMouseEnter={() => setFly(false)}>
              <Paperclip size={16} /> Add files or photos
            </button>
          )}
          {hasConnectors && (
            <div onMouseEnter={enter} onMouseLeave={leave} style={{ position: 'relative' }}>
              <button type="button" role="menuitem" aria-haspopup="menu" aria-expanded={fly}
                className={`pm-item${fly ? ' on' : ''}`} onClick={() => setFly((v) => !v)}>
                <Plug size={16} /> Connectors
                <span className="pm-badge">{connectedCount > 0 ? `${connectedCount} on` : ''}</span>
                <ChevronRight size={15} style={{ marginLeft: connectedCount > 0 ? 4 : 'auto' }} />
              </button>
              {fly && (
                <div className="pm-fly" role="menu" onMouseEnter={enter} onMouseLeave={leave}>
                  <div className="pm-fly-title">Connect your files and mail</div>
                  {connectors.map((c) => (
                    <div key={c.key} className="pm-row">
                      <span className="pm-logo"><c.Logo size={20} /></span>
                      <span className="pm-name">{c.name}</span>
                      {c.connected
                        ? <span className="pm-state ok"><CheckCircle2 size={13} /> Connected</span>
                        : <button type="button" className="pm-state link" onClick={() => { done(); onOpenConnectors(c.key); }}>Connect</button>}
                    </div>
                  ))}
                  <div className="pm-sep" />
                  <button type="button" role="menuitem" className="pm-item" onClick={() => { done(); onOpenConnectors(''); }}>
                    <ArrowUpRight size={16} /> Manage connectors
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
};

const btn = {
  background: 'transparent', border: 'none', display: 'flex', alignItems: 'center', justifyContent: 'center',
  cursor: 'pointer', padding: '6px', borderRadius: '50%',
};
