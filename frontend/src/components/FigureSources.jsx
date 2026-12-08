import React from 'react';
import { createPortal } from 'react-dom';
import { BookCheck, Calculator, TriangleAlert } from 'lucide-react';
import { FIGURE_PREFIX, footerParts, sourceLine } from '../services/figureLinks';

/**
 * Figures traced to the books. Each one is drawn green with a dotted underline; a click (or Enter) opens a card
 * saying where it came from: the report, the line, the period and the date of the data. The footer under the
 * answer says how many of its figures are linked.
 */

const CARD_WIDTH = 300;
const CARD_HEIGHT = 200;

function money(value) {
  const n = Number(value);
  return Number.isFinite(n) ? n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : String(value ?? '');
}

function dataDate(value) {
  if (!value) return '';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return String(value);
  return d.toLocaleString(undefined, { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' });
}

export function FigureChip({ figure, children }) {
  const [pos, setPos] = React.useState(null); // null = closed; else fixed coordinates of the card
  const ref = React.useRef(null);
  const cardRef = React.useRef(null);
  const cardId = `figure-src-card-${React.useId()}`;
  const source = figure.source || {};
  const open = pos !== null;

  React.useEffect(() => {
    if (!open) return undefined;
    const close = () => setPos(null);
    const outside = (e) => {
      if (!ref.current?.contains(e.target) && !cardRef.current?.contains(e.target)) close();
    };
    const onKey = (e) => { if (e.key === 'Escape') close(); };
    document.addEventListener('mousedown', outside);
    document.addEventListener('keydown', onKey);
    // A scroll anywhere (the page, or a table's own scroll box) would leave the card behind: close it.
    window.addEventListener('scroll', close, true);
    window.addEventListener('resize', close);
    return () => {
      document.removeEventListener('mousedown', outside);
      document.removeEventListener('keydown', onKey);
      window.removeEventListener('scroll', close, true);
      window.removeEventListener('resize', close);
    };
  }, [open]);

  const toggle = () => {
    if (open) { setPos(null); return; }
    const box = ref.current?.getBoundingClientRect();
    if (!box) return;
    // Below the figure; above it when there is no room below. Never past the screen's edges.
    const left = Math.max(8, Math.min(box.left, window.innerWidth - CARD_WIDTH - 8));
    const below = box.bottom + CARD_HEIGHT + 8 <= window.innerHeight || box.top < CARD_HEIGHT;
    setPos(below ? { left, top: box.bottom + 6 } : { left, bottom: window.innerHeight - box.top + 6 });
  };

  const line = sourceLine(source);
  const calc = source.kind === 'calculated';
  const unchecked = source.kind === 'unchecked';
  return (
    <span ref={ref} className={`figure-src ${calc ? 'is-calc' : ''} ${unchecked ? 'is-unchecked' : ''} ${open ? 'is-open' : ''}`}>
      <button
        type="button"
        className="figure-src-value"
        aria-expanded={open}
        aria-controls={cardId}
        title={unchecked ? 'Not checked against your books. Click for details.' : calc ? 'Worked out from your books. Click to see how.' : 'From your books. Click to see where.'}
        onClick={toggle}
      >
        {children}
      </button>
      {open && createPortal(
        <span ref={cardRef} className={`figure-src-card ${calc ? 'is-calc' : ''} ${unchecked ? 'is-unchecked' : ''}`} role="dialog" id={cardId} style={pos}
              aria-label="Where this figure comes from">
          <span className="figure-src-card-head">
            {unchecked ? <TriangleAlert size={14} aria-hidden="true" /> : calc ? <Calculator size={14} aria-hidden="true" /> : <BookCheck size={14} aria-hidden="true" />}
            {unchecked ? 'Not checked' : calc ? 'Worked out from your books' : 'From your books'}
          </span>
          <span className="figure-src-card-value">{figure.text}</span>
          {unchecked ? (
            <span className="figure-src-note">
              This figure is not in the data the AI read, and no calculation on that data gives it. Check it against
              your books before you rely on it.
            </span>
          ) : calc ? (
            <>
              <span className="figure-src-working">{source.formula}</span>
              {(source.parts || []).map((p, i) => (
                <span className="figure-src-part" key={i}>
                  <span>{p.sign && i > 0 ? `${p.sign} ` : ''}{p.label}</span>
                  <span>{money(p.value)}</span>
                </span>
              ))}
              {source.more > 0 && (
                <span className="figure-src-part"><span>… and {source.more} more {source.more === 1 ? 'row' : 'rows'}</span><span /></span>
              )}
              <span className="figure-src-part is-result"><span>Result</span><span>{money(source.result)}</span></span>
            </>
          ) : (
            <>
              <span className="figure-src-row"><span>Report</span><span>{source.report || '—'}</span></span>
              {line && <span className="figure-src-row"><span>Line</span><span>{line}</span></span>}
            </>
          )}
          {source.period && <span className="figure-src-row"><span>Period</span><span>{source.period}</span></span>}
          {source.earlier && (
            <span className="figure-src-row"><span>Taken from</span><span>An earlier answer in this chat</span></span>
          )}
          {source.data_as_of && (
            <span className="figure-src-row"><span>Data as of</span><span>{dataDate(source.data_as_of)}</span></span>
          )}
        </span>,
        document.body,
      )}
    </span>
  );
}

/** Wrap an `a` renderer so figure links draw as figures; every other link goes to `inner`. */
export function figureLinkRenderer(block, Inner) {
  const figures = block?.figures || [];
  return function FigureAwareLink(props) {
    const { href, children } = props;
    if (href && href.startsWith(FIGURE_PREFIX)) {
      const figure = figures[Number(href.slice(FIGURE_PREFIX.length))];
      return figure ? <FigureChip figure={figure}>{children}</FigureChip> : <>{children}</>;
    }
    return <Inner {...props} />;
  };
}

export function FigureSourcesFooter({ block }) {
  const parts = footerParts(block);
  if (!parts.length) return null;
  return (
    <div className="figure-src-footer">
      {parts.map((p) => (
        <span className="figure-src-key" key={p.kind}>
          <span className={`figure-src-dot ${p.kind === 'books' ? '' : `is-${p.kind}`}`} aria-hidden="true" />
          {p.label}
        </span>
      ))}
      <span className="figure-src-hint">click an underlined figure to see why</span>
    </div>
  );
}
