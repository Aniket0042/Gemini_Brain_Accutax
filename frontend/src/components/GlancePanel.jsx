import React from 'react';
import { Wallet, FileWarning, Receipt, Landmark, Bot, RefreshCw } from 'lucide-react';

const ICONS = { cash: Wallet, ar: FileWarning, ap: Receipt, vat: Landmark, bots: Bot };

/** Right-hand "Books at a glance" panel on the chat home. Each row asks about itself, or opens the bots inbox. */
export const GlancePanel = ({ rows, loading, failed, onAsk, onOpenInbox, onRefresh }) => (
  <aside className="glance-panel" aria-label="Books at a glance">
    <div className="glance-head">
      <h2>Books at a glance</h2>
      <button type="button" className="glance-refresh" onClick={onRefresh} aria-label="Refresh figures" title="Refresh figures">
        <RefreshCw size={14} aria-hidden="true" />
      </button>
    </div>
    {loading && !rows.length ? (
      <ul className="glance-list" aria-busy="true">
        {[0, 1, 2, 3].map((i) => <li key={i} className="glance-skeleton" />)}
      </ul>
    ) : !rows.length ? (
      <p className="glance-empty">{failed ? 'The figures could not be loaded just now.' : 'No figures for this selection yet.'}</p>
    ) : (
      <ul className="glance-list">
        {rows.map((r) => {
          const Icon = ICONS[r.key] || Wallet;
          return (
            <li key={r.key}>
              <button type="button" className={`glance-row tone-${r.tone}`} onClick={() => (r.openInbox ? onOpenInbox() : onAsk(r.prompt))}>
                <span className="glance-icon" aria-hidden="true"><Icon size={16} /></span>
                <span className="glance-text">
                  <span className="glance-label">{r.label}</span>
                  <span className="glance-value">{r.value}</span>
                  {r.sub && <span className="glance-sub">{r.sub}</span>}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    )}
    <p className="glance-foot">Figures come from your books and update as they change. Click one to ask about it.</p>
  </aside>
);
