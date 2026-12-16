import React, { useEffect, useRef, useState } from 'react';
import { Bot, ChevronDown, Plus, List } from 'lucide-react';

/** "Bots" chip in the composer: jump to one of your bots, make a new one, or open the bots page. */
export const BotsMenu = ({ bots = [], onOpenBot, onNewBot, onManage }) => {
  const [open, setOpen] = useState(false);
  const wrapRef = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    const onDown = (e) => { if (wrapRef.current && !wrapRef.current.contains(e.target)) setOpen(false); };
    const onKey = (e) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => { document.removeEventListener('mousedown', onDown); document.removeEventListener('keydown', onKey); };
  }, [open]);

  const run = (fn) => () => { setOpen(false); fn?.(); };

  return (
    <div className="bots-menu" ref={wrapRef}>
      <button
        type="button"
        className={`bots-menu-trigger${open ? ' is-open' : ''}`}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        title="Your bots"
      >
        <Bot size={14} aria-hidden="true" />
        <span>Bots</span>
        <ChevronDown size={13} aria-hidden="true" />
      </button>
      {open && (
        <div className="bots-menu-pop" role="menu">
          {bots.length === 0 ? (
            <div className="bots-menu-empty">No bots yet</div>
          ) : (
            bots.map((b) => (
              <button key={b.id} type="button" role="menuitem" className="bots-menu-item" onClick={run(() => onOpenBot?.(b.id))}>
                <span className={`sb-bot-dot is-${b.status}`} aria-hidden="true" />
                <span className="bots-menu-name">{b.name}</span>
              </button>
            ))
          )}
          <div className="bots-menu-sep" />
          <button type="button" role="menuitem" className="bots-menu-item" onClick={run(onNewBot)}>
            <Plus size={14} aria-hidden="true" /><span>New bot</span>
          </button>
          <button type="button" role="menuitem" className="bots-menu-item" onClick={run(onManage)}>
            <List size={14} aria-hidden="true" /><span>All bots</span>
          </button>
        </div>
      )}
    </div>
  );
};
