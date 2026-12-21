import React from 'react';
import { safeHref, safeImageSrc } from '../services/safeUrl';

/**
 * ReactMarkdown `a` renderer shared by every markdown view: a link to another page (an invoice,
 * bill or journal in Accutax, an FTA document) opens in a new tab, so the chat stays open.
 * In-page links (#anchors) keep their default behaviour. A link that is not http(s), mailto, tel,
 * relative or an anchor (javascript:, data:, ...) shows as plain text (KAN-171).
 */
export function MarkdownLink({ node, href, children, ...props }) {
  const safe = safeHref(href);
  if (safe === undefined) return <span>{children}</span>;
  if (/^https?:\/\//i.test(safe)) {
    return (
      <a href={safe} target="_blank" rel="noopener noreferrer" {...props}>
        {children}
      </a>
    );
  }
  return <a href={safe} {...props}>{children}</a>;
}

/**
 * ReactMarkdown `img` renderer: an image loads only from this site or as inline data. An image on
 * another host would be fetched as soon as the answer shows, and its URL can carry figures out of
 * the page, so it shows as its alt text instead (KAN-171).
 */
export function MarkdownImage({ node, src, alt, ...props }) {
  if (safeImageSrc(src)) return <img src={src} alt={alt || ''} {...props} />;
  return <span className="md-image-blocked" title="Image from another site not shown">{alt ? `[image: ${alt}]` : '[image]'}</span>;
}

export const linkComponents = { a: MarkdownLink, img: MarkdownImage };
