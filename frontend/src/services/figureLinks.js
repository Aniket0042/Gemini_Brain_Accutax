/**
 * Figures traced to the books: find them in the answer's markdown tree and turn each into a link the chat draws
 * as a green, clickable figure.
 *
 * The backend sends a `figure_sources` block: each figure as written in the answer ("94,000", "45%", "1.2m") with
 * its source (report, line, period, data date). remarkFigureLinks() is a remark plugin: it walks the markdown tree
 * and wraps each traced figure found in plain text in a link to "#figure-src-<i>". The `a` renderer draws those
 * links as figures with a source card. Text inside links and code is left alone.
 */

export const FIGURE_PREFIX = '#figure-src-';

/** The figure_sources block of a response, or null. */
export function figureSourcesOf(blocks) {
  if (!Array.isArray(blocks)) return null;
  const block = blocks.find((b) => b?.type === 'figure_sources');
  return block && Array.isArray(block.figures) && block.figures.length ? block : null;
}

const MONTHS = '(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?'
  + '|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\\b';

function escape(text) {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

/**
 * One pattern for every figure. A figure is matched only as a whole number: not inside a longer number
 * ("94,000" never in "194,000.50"), not as the day of a date ("30 Sep"). "45%" also matches "45 %", and the
 * letter scales ("1.2m") match either case.
 */
export function figurePattern(figures) {
  const parts = (figures || [])
    .map((f, i) => {
      const m = /^([\d.,]+)(%|[a-z]+)?$/i.exec(String(f?.text || ''));
      if (!m) return null;
      const scale = m[2] ? (m[2] === '%' ? '\\s?%' : `\\s?${escape(m[2])}\\b`) : '';
      return { i, source: `${escape(m[1])}${scale}`, len: m[0].length };
    })
    .filter(Boolean)
    // Longest first, so "1,250.50" wins over "1,250".
    .sort((a, b) => b.len - a.len);
  if (!parts.length) return null;
  const alternatives = parts.map((p) => `(${p.source})`).join('|');
  return {
    regex: new RegExp(`(?<![\\w.,])(?<!\\d\\s?[–—-]\\s?)(?<!-[a-z]{3}-)(?:${alternatives})(?!\\d|,\\d|\\.\\d|\\s+${MONTHS}|\\s?[–—-]\\s?\\d|-[a-z]{3}-)`, 'gi'),
    order: parts.map((p) => p.i),
  };
}

/** `text` split into plain pieces and figure pieces ({ text, index }). */
export function splitFigures(text, pattern) {
  if (!text || !pattern) return [{ text }];
  const pieces = [];
  let last = 0;
  pattern.regex.lastIndex = 0;
  for (const m of text.matchAll(pattern.regex)) {
    const group = m.slice(1).findIndex((g) => g !== undefined);
    if (group < 0) continue;
    if (m.index > last) pieces.push({ text: text.slice(last, m.index) });
    pieces.push({ text: m[0], index: pattern.order[group] });
    last = m.index + m[0].length;
  }
  if (last < text.length) pieces.push({ text: text.slice(last) });
  return pieces.length ? pieces : [{ text }];
}

const SKIP = new Set(['link', 'linkReference', 'code', 'inlineCode', 'definition', 'html']);

function transform(node, pattern) {
  if (!node || !Array.isArray(node.children) || SKIP.has(node.type)) return;
  const out = [];
  for (const child of node.children) {
    if (child.type === 'text') {
      for (const piece of splitFigures(child.value, pattern)) {
        if (piece.index === undefined) out.push({ type: 'text', value: piece.text });
        else out.push({
          type: 'link',
          url: `${FIGURE_PREFIX}${piece.index}`,
          children: [{ type: 'text', value: piece.text }],
        });
      }
    } else {
      transform(child, pattern);
      out.push(child);
    }
  }
  node.children = out;
}

/** Remark plugin: wrap the traced figures in links to their sources. */
export function remarkFigureLinks(figures) {
  const pattern = figurePattern(figures);
  return () => (tree) => {
    if (pattern) transform(tree, pattern);
  };
}

/** The line a source sits on, in plain words: "Net profit · Acme Trading LLC". */
export function sourceLine(source) {
  return [source?.field, source?.row].filter(Boolean).join(' · ');
}

/** The footer under an answer: "12 of 14 figures linked to your books · 3 worked out · 2 not checked". */
export function footerText(block) {
  const traced = Number(block?.traced) || 0;
  const checked = Number(block?.checked) || 0;
  const calculated = Number(block?.calculated) || 0;
  const unchecked = Number(block?.unchecked) || 0;
  if (!traced && !unchecked) return '';
  const noun = checked === 1 ? 'figure' : 'figures';
  const parts = [];
  if (traced) {
    parts.push(traced >= checked
      ? `All ${checked} ${noun} linked to your books`
      : `${traced} of ${checked} ${noun} linked to your books`);
  } else {
    parts.push(`0 of ${checked} ${noun} linked to your books`);
  }
  if (calculated) parts.push(`${calculated} worked out`);
  if (unchecked) parts.push(`${unchecked} not checked`);
  return parts.join(' · ');
}

/** The legend under an answer: one entry per kind of underline used, with its count. */
export function footerParts(block) {
  const traced = Number(block?.traced) || 0;
  const calculated = Number(block?.calculated) || 0;
  const unchecked = Number(block?.unchecked) || 0;
  const books = Math.max(0, traced - calculated);
  const parts = [];
  if (books) parts.push({ kind: 'books', label: `${books} from your books` });
  if (calculated) parts.push({ kind: 'calc', label: `${calculated} worked out` });
  if (unchecked) parts.push({ kind: 'unchecked', label: `${unchecked} not checked` });
  return parts;
}

/** The traced figure a displayed value ("AED 3,408,829.31", "10.5%") stands for, or null. */
export function figureForText(figures, value) {
  if (!Array.isArray(figures) || !figures.length) return null;
  const m = /\d[\d,]*(?:\.\d+)?\s?(?:%|[kKmM]\b|bn\b)?/.exec(String(value ?? ''));
  if (!m) return null;
  const wanted = m[0].replace(/\s/g, '').toLowerCase();
  return figures.find((f) => String(f?.text || '').replace(/\s/g, '').toLowerCase() === wanted) || null;
}
