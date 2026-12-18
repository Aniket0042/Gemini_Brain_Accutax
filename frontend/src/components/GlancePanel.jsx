import React, { useEffect, useState } from 'react';
import { Wallet, FileWarning, Receipt, Landmark, Bot, RefreshCw, ArrowLeft, ChevronRight, ArrowRightLeft, PanelRightClose, PanelRightOpen } from 'lucide-react';
import { fetchGlanceDetail } from '../services/api';
import { money } from './glance';

const ICONS = { cash: Wallet, ar: FileWarning, ap: Receipt, vat: Landmark, bots: Bot, reconcile: ArrowRightLeft };

// Amounts in the table without the currency (it is in the column heading when all rows share one).
const plain = (v) => {
  const n = Number(v);
  return Number.isFinite(n) ? n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : '—';
};
const cell = (col, row, currency) => {
  const v = row[col.key];
  if (col.key !== 'amount') return v;
  return currency ? plain(v) : money(v, row.currency);
};

/** "Behind this answer": the records under one figure, with a button that asks the AI about it. */
const Evidence = ({ row, orgIds, onBack, onAsk, onCollapse }) => {
  const [state, setState] = useState({ loading: true, data: null, error: '' });
  useEffect(() => {
    let cancelled = false;
    setState({ loading: true, data: null, error: '' });
    fetchGlanceDetail(row.kind, orgIds)
      .then((data) => { if (!cancelled) setState({ loading: false, data, error: '' }); })
      .catch((e) => { if (!cancelled) setState({ loading: false, data: null, error: e.message }); });
    return () => { cancelled = true; };
  }, [row.kind, orgIds.join(',')]);
  const { loading, data, error } = state;
  const totalText = data?.total == null ? null : data.total_is_count ? Number(data.total).toLocaleString() : money(data.total, data.currency);
  return (
    <div className="glance-evidence">
      <div className="glance-ev-top">
        <button type="button" className="glance-back" onClick={onBack}>
          <ArrowLeft size={14} aria-hidden="true" /> Books at a glance
        </button>
        {onCollapse && (
          <button type="button" className="glance-refresh" onClick={onCollapse} aria-label="Hide books at a glance" title="Hide books at a glance">
            <PanelRightClose size={15} aria-hidden="true" />
          </button>
        )}
      </div>
      <div>
        <p className="glance-ev-kicker">Behind this answer</p>
        <h2 className="glance-ev-title">{row.label}</h2>
        <p className="glance-ev-amount">{row.value}</p>
      </div>
      {loading && <div className="glance-skeleton" aria-busy="true" style={{ height: 120 }} />}
      {error && <p className="glance-empty" role="alert">{error}</p>}
      {data && !data.rows.length && <p className="glance-empty">No records behind this figure.</p>}
      {data && data.rows.length > 0 && data.columns.some((c) => c.key === 'party') && (
        // Invoices and bills: two lines a row (who, then number and days late) so it fits the narrow panel.
        <ul className="glance-docs">
          <li className="glance-docs-head" aria-hidden="true">
            <span>{data.columns.find((c) => c.key === 'party').label}</span>
            <span>{data.currency ? `Amount (${data.currency})` : 'Amount'}</span>
          </li>
          {data.rows.map((r, i) => (
            <li key={i}>
              <span className="glance-doc-main">
                <span className="glance-doc-party">{r.party || '—'}</span>
                <span className="glance-doc-meta">{[r.number, r.late && `${r.late} late`].filter(Boolean).join(' · ')}</span>
              </span>
              <span className="glance-doc-amount">{data.currency ? plain(r.amount) : money(r.amount, r.currency)}</span>
            </li>
          ))}
        </ul>
      )}
      {data && data.rows.length > 0 && !data.columns.some((c) => c.key === 'party') && (
        <div className="glance-table-wrap">
          <table className="glance-table">
            <thead>
              <tr>{data.columns.map((c) => <th key={c.key} scope="col" className={c.align === 'right' ? 'is-right' : ''}>{c.key === 'amount' && data.currency ? `${c.label} (${data.currency})` : c.label}</th>)}</tr>
            </thead>
            <tbody>
              {data.rows.map((r, i) => (
                <tr key={i}>{data.columns.map((c) => <td key={c.key} className={`${c.align === 'right' ? 'is-right' : ''} col-${c.key}`}>{cell(c, r, data.currency)}</td>)}</tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {data?.truncated && <p className="glance-foot" style={{ paddingTop: 0 }}>Showing the first {data.rows.length} records.</p>}
      {data && totalText != null && data.rows.length > 0 && (
        <p className="glance-total"><span>{data.total_label}</span><b>{totalText}</b></p>
      )}
      {data?.note && <p className="glance-foot" style={{ paddingTop: 0 }}>{data.note}</p>}
      <button type="button" className="glance-ask" onClick={() => onAsk(row.prompt)}>Ask about this</button>
    </div>
  );
};

/** Right-hand "Books at a glance" panel on the chat home. A row opens the records behind it; the bots row opens the inbox. */
export const GlancePanel = ({ rows, loading, failed, orgIds = [], onAsk, onOpenInbox, onRefresh, collapsed = false, onToggleCollapsed }) => {
  const [openKey, setOpenKey] = useState(null);
  if (collapsed) {
    return (
      <aside className="glance-rail" aria-label="Books at a glance">
        <button type="button" className="glance-refresh" onClick={onToggleCollapsed} aria-label="Show books at a glance" title="Show books at a glance">
          <PanelRightOpen size={15} aria-hidden="true" />
        </button>
      </aside>
    );
  }
  const open = rows.find((r) => r.key === openKey && r.kind);
  if (open) return <aside className="glance-panel" aria-label="Books at a glance"><Evidence row={open} orgIds={orgIds} onBack={() => setOpenKey(null)} onAsk={onAsk} onCollapse={onToggleCollapsed} /></aside>;
  return (
    <aside className="glance-panel" aria-label="Books at a glance">
      <div className="glance-head">
        <h2>Books at a glance</h2>
        <span className="glance-head-actions">
          <button type="button" className="glance-refresh" onClick={onRefresh} aria-label="Refresh figures" title="Refresh figures">
            <RefreshCw size={14} aria-hidden="true" />
          </button>
          {onToggleCollapsed && (
            <button type="button" className="glance-refresh" onClick={onToggleCollapsed} aria-label="Hide books at a glance" title="Hide books at a glance">
              <PanelRightClose size={15} aria-hidden="true" />
            </button>
          )}
        </span>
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
                <button type="button" className={`glance-row tone-${r.tone}`} onClick={() => (r.openInbox ? onOpenInbox() : setOpenKey(r.key))}>
                  <span className="glance-icon" aria-hidden="true"><Icon size={16} /></span>
                  <span className="glance-text">
                    <span className="glance-label">{r.label}</span>
                    <span className="glance-value">{r.value}</span>
                    {r.sub && <span className="glance-sub">{r.sub}</span>}
                  </span>
                  <ChevronRight size={14} className="glance-chev" aria-hidden="true" />
                </button>
              </li>
            );
          })}
        </ul>
      )}
      <p className="glance-foot">Figures come from your books and update as they change. Click one to see the records behind it.</p>
    </aside>
  );
};
