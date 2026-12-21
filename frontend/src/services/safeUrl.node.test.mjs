// Run: node --test src/services/safeUrl.node.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { safeHref, safeImageSrc } from './safeUrl.js';

const ORIGIN = 'https://assistant.zereco.ai';

test('ordinary links pass', () => {
  for (const href of ['https://app.zereco.ai/sales/invoice-details/12', 'http://example.com', 'mailto:a@b.co',
    'tel:+97140000000', '#fig-3', '/settings', 'invoices/12', 'cite:2', 'fig:1']) {
    assert.ok(safeHref(href) !== undefined || /^(cite|fig):/.test(href), href);
  }
  assert.equal(safeHref('https://a.b/c'), 'https://a.b/c');
});

test('script and data links are refused, however they are disguised', () => {
  for (const href of ['javascript:alert(1)', 'JavaScript:alert(1)', ' javascript:alert(1)', 'java\tscript:alert(1)',
    'java\nscript:alert(1)', '\u0001javascript:alert(1)', 'vbscript:msgbox(1)', 'data:text/html,<script>alert(1)</script>',
    'file:///etc/passwd', '//evil.example/x', '', null, undefined, 42]) {
    assert.equal(safeHref(href), undefined, String(href));
  }
});

test('images load only from this site or as inline data', () => {
  assert.ok(safeImageSrc('data:image/png;base64,iVBORw0KGgo=', ORIGIN));
  assert.ok(safeImageSrc('/api/v1/reports/1/chart.png', ORIGIN));
  assert.ok(safeImageSrc(`${ORIGIN}/x.png`, ORIGIN));
  assert.ok(safeImageSrc(`blob:${ORIGIN}/0b1c`, ORIGIN));
});

test('outside images, which would leak data in their URL, are refused', () => {
  for (const src of ['https://evil.example/p.png?d=648454.86', 'http://evil.example/x.gif', '//evil.example/x.png',
    `${ORIGIN}.evil.example/x.png`, 'javascript:alert(1)', 'data:image/svg+xml,<svg onload=alert(1)>',
    'data:text/html;base64,PHNjcmlwdD4=', 'blob:https://evil.example/1', '', null]) {
    assert.equal(safeImageSrc(src, ORIGIN), false, String(src));
  }
});
