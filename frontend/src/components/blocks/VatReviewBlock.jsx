import React, { useState } from 'react';
import { AlertTriangle, ExternalLink, Info, Check, Undo2, MessageCircleQuestion } from 'lucide-react';
import { dismissFinding, isDismissed, restoreFinding } from '../../services/findings';
import { safeHref } from '../../services/safeUrl';

/** A number as people write it: 1,293.48. Text from the server (a Decimal as a string) is read as a number. */
export function formatAmount(value) {
  const n = typeof value === 'string' ? Number(value) : value;
  if (n === null || n === undefined || Number.isNaN(n)) return '';
  return n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

/** "1 Mar 2026" from "2026-03-01"; the text itself when it is not a date. */
export function formatDay(value) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value || ''));
  if (!m) return value || '';
  const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  return `${Number(m[3])} ${months[Number(m[2]) - 1]} ${m[1]}`;
}

function Chip({ level, children }) {
  return <span className={`vr-chip vr-level-${level || 'none'}`}>{children}</span>;
}

function Summary({ block }) {
  const s = block.summary || {};
  const chips = [];
  if (s.duplicate_groups) chips.push(<Chip key="dup" level="medium">{s.duplicate_groups} possible {s.duplicate_groups === 1 ? 'duplicate' : 'duplicates'}</Chip>);
  if (s.high) chips.push(<Chip key="high" level="high">{s.high} high</Chip>);
  if (s.medium) chips.push(<Chip key="med" level="medium">{s.medium} medium</Chip>);
  if (s.low) chips.push(<Chip key="low" level="low">{s.low} low</Chip>);
  if (!chips.length) return <Chip level="good">Nothing found by these rules</Chip>;
  return chips;
}

function BillRow({ bill, currency }) {
  return (
    <li className="vr-bill">
      {bill.url
        ? <a href={safeHref(bill.url)} target="_blank" rel="noreferrer" className="vr-bill-number">{bill.number}<ExternalLink size={11} aria-hidden="true" /></a>
        : <span className="vr-bill-number">{bill.number}</span>}
      <span className="vr-bill-date">{formatDay(bill.date)}</span>
      <span className="vr-bill-supplier" title={bill.supplier || ''}>{bill.supplier}</span>
      <span className="vr-bill-amount">{currency ? `${currency} ` : ''}{formatAmount(bill.amount)}</span>
    </li>
  );
}

/** The question "Ask why" sends about one item. */
function whyQuestion(item) {
  const numbers = (item.bills || []).map((b) => b.number).filter(Boolean);
  const which = numbers.length ? ` (${numbers.length > 1 ? 'bills' : 'bill'} ${numbers.join(', ')})` : '';
  return `Why is "${item.title}"${which} flagged? Explain what was checked, what makes it look wrong, and what I should look at to confirm it.`;
}

/** Open bill / Open bills: a group's bills open one per click (a browser opens one new tab per click). */
function OpenBills({ bills }) {
  const linked = bills.filter((b) => b.url);
  const [next, setNext] = useState(0);
  if (!linked.length) return null;
  const many = linked.length > 1;
  const label = !many ? 'Open bill' : next === 0 ? `Open bills (${linked.length})` : `Open next (${next + 1} of ${linked.length})`;
  return (
    <button type="button" className="vr-action" onClick={() => {
      safeHref(linked[next].url) && window.open(safeHref(linked[next].url), '_blank', 'noopener');
      setNext((next + 1) % linked.length);
    }}>
      <ExternalLink size={12} aria-hidden="true" />{label}
    </button>
  );
}

function Item({ item, showOrganization, onAsk }) {
  const [dismissed, setDismissed] = useState(() => isDismissed(item.key));
  const notWord = item.kind === 'duplicate' ? 'Not a duplicate' : 'Not a problem';
  if (dismissed) {
    return (
      <article className="vr-item vr-item-dismissed">
        <Check size={13} aria-hidden="true" />
        <span className="vr-dismissed-text">{item.title} · marked {notWord.toLowerCase()}. The next review leaves it out.</span>
        <button type="button" className="vr-action vr-undo" onClick={() => { restoreFinding(item.key); setDismissed(false); }}>
          <Undo2 size={12} aria-hidden="true" />Undo
        </button>
      </article>
    );
  }
  return (
    <article className={`vr-item vr-level-${item.level || 'none'}`}>
      <header className="vr-item-head">
        <Chip level={item.level}>{item.level_word}</Chip>
        <h4 className="vr-item-title">{item.title}</h4>
        {showOrganization && item.organization && <span className="vr-item-org">{item.organization}</span>}
      </header>
      {item.why && <p className="vr-item-why">{item.why}</p>}
      <ul className="vr-bills">
        {(item.bills || []).map((b, i) => <BillRow key={`${b.number}-${i}`} bill={b} currency={item.currency} />)}
      </ul>
      {item.more > 0 && <p className="vr-more">and {item.more} more {item.more === 1 ? 'bill' : 'bills'} in this group</p>}
      {item.kind === 'duplicate' && item.extra_amount > 0 && (
        <p className="vr-extra">{item.currency ? `${item.currency} ` : ''}{formatAmount(item.extra_amount)} would be counted twice if these are repeats.</p>
      )}
      <div className="vr-actions">
        <OpenBills bills={item.bills || []} />
        {item.key && (
          <button type="button" className="vr-action" onClick={() => { dismissFinding(item.key, item.title); setDismissed(true); }}>
            <Check size={12} aria-hidden="true" />{notWord}
          </button>
        )}
        {onAsk && (
          <button type="button" className="vr-action" onClick={() => onAsk(whyQuestion(item))}>
            <MessageCircleQuestion size={12} aria-hidden="true" />Ask why
          </button>
        )}
      </div>
    </article>
  );
}

/** Reverse charge by supplier: the bills already coded in the books (Box 3 and Box 10) and the ones to confirm. */
function ReverseCharge({ groups, showOrganization }) {
  if (!groups || !groups.length) return null;
  return groups.map((g, gi) => (
    <div key={gi} className="vr-rc">
      <h4 className="vr-item-title">Reverse charge by supplier{showOrganization && g.organization ? ` · ${g.organization}` : ''}</h4>
      <div style={{ overflowX: 'auto' }}>
        <table className="vr-rc-table" style={{ width: '100%', borderCollapse: 'collapse', fontSize: 'var(--text-xs)', minWidth: '420px' }}>
          <thead>
            <tr style={{ textAlign: 'left', color: 'var(--ink-faint)', borderBottom: '1px solid var(--border)' }}>
              <th style={{ padding: '4px 6px' }}>Supplier</th>
              <th style={{ padding: '4px 6px' }}>Bills</th>
              <th style={{ padding: '4px 6px', textAlign: 'right' }}>Net{g.currency ? ` (${g.currency})` : ''}</th>
              <th style={{ padding: '4px 6px', textAlign: 'right' }}>VAT 5%</th>
              <th style={{ padding: '4px 6px' }}>Status</th>
            </tr>
          </thead>
          <tbody>
            {g.rows.map((r, i) => (
              <tr key={i} style={{ borderBottom: '1px solid var(--border)' }}>
                <td style={{ padding: '4px 6px' }}>{r.supplier}{r.country ? ` (${r.country})` : ''}</td>
                <td style={{ padding: '4px 6px' }}>{r.bills}</td>
                <td style={{ padding: '4px 6px', textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>{formatAmount(r.net)}</td>
                <td style={{ padding: '4px 6px', textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>{formatAmount(r.vat)}</td>
                <td style={{ padding: '4px 6px' }}>
                  <Chip level={r.state === 'already' ? 'good' : 'medium'}>{r.state === 'already' ? 'In Box 3/10' : 'To confirm'}</Chip>
                </td>
              </tr>
            ))}
            <tr>
              <td style={{ padding: '4px 6px', fontWeight: 700 }}>Total</td>
              <td />
              <td style={{ padding: '4px 6px', textAlign: 'right', fontWeight: 700 }}>{formatAmount(g.net)}</td>
              <td style={{ padding: '4px 6px', textAlign: 'right', fontWeight: 700 }}>{formatAmount(g.vat)}</td>
              <td />
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  ));
}

/** What a VAT review of the books found: totals, patterns, then each duplicate group and odd bill with its bills. */
export function VatReviewBlock({ block, onAsk }) {
  const items = block.items || [];
  const organizations = new Set(items.map((i) => i.organization).filter(Boolean));
  const period = block.period ? `${formatDay(block.period.start)} to ${formatDay(block.period.end)}` : '';
  return (
    <section className="vr-card" aria-label="VAT review">
      <header className="vr-head">
        <h3 className="vr-title"><AlertTriangle size={15} aria-hidden="true" />VAT review{block.side === 'sales' ? ' of sales invoices' : ''}</h3>
        <span className="vr-sub">{period}{period && block.bills_checked != null ? ' · ' : ''}{block.bills_checked != null ? `${block.bills_checked.toLocaleString('en-US')} ${block.side === 'sales' ? 'invoices' : 'bills'} checked` : ''}</span>
        <div className="vr-summary"><Summary block={block} /></div>
      </header>
      {block.dismissed > 0 && (
        <p className="vr-pattern vr-dismissed-note"><Check size={14} aria-hidden="true" />
          {block.dismissed} {block.dismissed === 1 ? 'item' : 'items'} you marked as not a problem {block.dismissed === 1 ? 'was' : 'were'} left out.</p>
      )}
      {(block.patterns || []).map((text, i) => (
        <p key={i} className="vr-pattern"><Info size={14} aria-hidden="true" />{text}</p>
      ))}
      {items.length > 0 && (
        <div className="vr-items">
          {items.map((item, i) => <Item key={item.key || i} item={item} showOrganization={organizations.size > 1} onAsk={onAsk} />)}
        </div>
      )}
      <ReverseCharge groups={block.reverse_charge} showOrganization={(block.reverse_charge || []).length > 1} />
      {(block.notes || []).map((text, i) => <p key={i} className="vr-note">{text}</p>)}
    </section>
  );
}
