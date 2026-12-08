import React from 'react';
import { createPortal } from 'react-dom';
import { BookCheck } from 'lucide-react';
import { FIGURE_PREFIX, footerText, sourceLine } from '../services/figureLinks';

/**
 * Figures traced to the books. Each one is drawn green with a dotted underline; a click (or Enter) opens a card
 * saying where it came from: the report, the line, the period and the date of the data. The footer under the
 * answer says how many of its figures are linked.
 */

const CARD_WIDTH = 300;
const CARD_HEIGHT = 200;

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
  return (
    <span ref={ref} className={`figure-src ${open ? 'is-open' : ''}`}>
      <button
        type="button"
        className="figure-src-value"
        aria-expanded={open}
        aria-controls={cardId}
        title="From your books. Click to see where."
        onClick={toggle}
      >
        {children}
      </button>
      {open && createPortal(
        <span ref={cardRef} className="figure-src-card" role="dialog" id={cardId} style={pos}
              aria-label="Where this figure comes from">
          <span className="figure-src-card-head">
            <BookCheck size={14} aria-hidden="true" /> From your books
          </span>
          <span className="figure-src-card-value">{figure.text}</span>
          <span className="figure-src-row"><span>Report</span><span>{source.report || '—'}</span></span>
          {line && <span className="figure-src-row"><span>Line</span><span>{line}</span></span>}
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
  const text = footerText(block);
  if (!text) return null;
  return (
    <div className="figure-src-footer">
      <span className="figure-src-dot" aria-hidden="true" />
      {text}
      <span className="figure-src-hint"> · click a green figure to see its source</span>
    </div>
  );
}
