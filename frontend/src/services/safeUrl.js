/**
 * safeUrl.js — URLs taken from AI answers or from data the AI echoes (KAN-171).
 *
 * React 18 still renders `href="javascript:..."` (it only warns), and a markdown image makes the
 * browser fetch its URL the moment it shows. Text in the books can reach an answer, so every link and
 * image built from an answer or a record goes through these two checks.
 */

const SAFE_LINK = /^(https?:|mailto:|tel:)/i;

/** The href to render, or undefined when it is not http(s), mailto, tel, a relative path or an #anchor. */
export function safeHref(href) {
  if (typeof href !== 'string') return undefined;
  // Browsers ignore control characters and spaces inside a scheme ("java\tscript:"); strip them first.
  const url = href.replace(/[\u0000-\u0020\u007f-\u009f]/g, '');
  if (!url) return undefined;
  if (url.startsWith('#') || url.startsWith('/') && !url.startsWith('//')) return href.trim();
  if (SAFE_LINK.test(url)) return href.trim();
  // A relative path without a scheme ("invoices/12"): no ":" before the first "/", "?" or "#".
  const head = url.split(/[/?#]/)[0];
  if (!head.includes(':') && !url.startsWith('//')) return href.trim();
  return undefined;
}

/** True for an image the page may load: a data: image, or a URL on this site. Never another host. */
export function safeImageSrc(src, origin = globalThis.location?.origin) {
  if (typeof src !== 'string') return false;
  const url = src.replace(/[\u0000-\u0020\u007f-\u009f]/g, '');
  if (/^data:image\/(png|jpe?g|gif|webp);base64,/i.test(url)) return true;
  if (url.startsWith('blob:') && origin && url.startsWith(`blob:${origin}`)) return true;
  if (url.startsWith('/') && !url.startsWith('//')) return true;
  return Boolean(origin) && url.startsWith(`${origin}/`);
}
