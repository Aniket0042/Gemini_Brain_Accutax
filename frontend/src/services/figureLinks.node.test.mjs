// Run: node --test src/services/figureLinks.node.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { figurePattern, splitFigures, remarkFigureLinks, footerText, footerParts, figureSourcesOf, FIGURE_PREFIX } from './figureLinks.js';

const figures = [
  { text: '94,000', source: { report: 'Profit and loss' } },
  { text: '45%', source: { report: 'Profit and loss' } },
  { text: '1.2m', source: { report: 'Sales' } },
  { text: '30', source: { report: 'Receivables (aged)' } },
];

function figuresIn(text) {
  return splitFigures(text, figurePattern(figures)).filter((p) => p.index !== undefined).map((p) => [p.text, p.index]);
}

test('figures are found as whole numbers', () => {
  assert.deepEqual(figuresIn('Net profit was AED 94,000, a margin of 45%.'), [['94,000', 0], ['45%', 1]]);
  assert.deepEqual(figuresIn('Sales reached 1.2M and 45 % margin'), [['1.2M', 2], ['45 %', 1]]);
  assert.deepEqual(figuresIn('Total 194,000 and 94,000.50'), []);
});

test('a day of a date is not a figure', () => {
  assert.deepEqual(figuresIn('Due on 30 Sep 2026, 30 invoices overdue'), [['30', 3]]);
  assert.deepEqual(figuresIn('Period 2026-30'), []);
});

test('plain text around figures is kept', () => {
  const pieces = splitFigures('A 94,000 B', figurePattern(figures));
  assert.equal(pieces.map((p) => p.text).join(''), 'A 94,000 B');
});

test('the remark plugin links figures and leaves links and code alone', () => {
  const tree = {
    type: 'root',
    children: [{
      type: 'paragraph',
      children: [
        { type: 'text', value: 'Profit 94,000 ' },
        { type: 'inlineCode', value: '94,000' },
        { type: 'link', url: 'https://x', children: [{ type: 'text', value: '94,000' }] },
      ],
    }],
  };
  remarkFigureLinks(figures)()(tree);
  const kids = tree.children[0].children;
  assert.equal(kids[1].type, 'link');
  assert.equal(kids[1].url, `${FIGURE_PREFIX}0`);
  assert.equal(kids[3].type, 'inlineCode');
  assert.equal(kids[4].url, 'https://x');
  assert.equal(kids[4].children[0].value, '94,000');
});

test('footer and block lookup', () => {
  assert.equal(footerText({ traced: 3, checked: 3 }), 'All 3 figures linked to your books');
  assert.equal(footerText({ traced: 2, checked: 5 }), '2 of 5 figures linked to your books');
  assert.equal(footerText({ traced: 0, checked: 5 }), '');
  assert.equal(figureSourcesOf([{ type: 'markdown' }]), null);
  assert.equal(figureSourcesOf([{ type: 'figure_sources', figures }]).figures.length, 4);
});

test('a date written 27-Dec-26 holds no figure', () => {
  assert.deepEqual(figuresIn('Week ending 27-Dec-26 and 03-Jan-27'), []);
});

test('the ends of a range are not figures', () => {
  assert.deepEqual(figuresIn('Bucket 1–30 days and 31-60 days'), []);
  assert.deepEqual(figuresIn('Over 94,000 for 30 days'), [['94,000', 0], ['30', 3]]);
});

test('footer counts the figures worked out', () => {
  assert.equal(footerText({ traced: 5, checked: 6, calculated: 2 }), '5 of 6 figures linked to your books · 2 worked out');
  assert.equal(footerText({ traced: 3, checked: 3, calculated: 0 }), 'All 3 figures linked to your books');
});

test('footer counts the figures not checked', () => {
  assert.equal(footerText({ traced: 4, checked: 6, calculated: 1, unchecked: 2 }),
    '4 of 6 figures linked to your books · 1 worked out · 2 not checked');
  assert.equal(footerText({ traced: 0, checked: 2, unchecked: 2 }), '0 of 2 figures linked to your books · 2 not checked');
});

test('the legend has one entry per kind used', () => {
  assert.deepEqual(footerParts({ traced: 5, calculated: 2, unchecked: 1 }), [
    { kind: 'books', label: '3 from your books' },
    { kind: 'calc', label: '2 worked out' },
    { kind: 'unchecked', label: '1 not checked' },
  ]);
  assert.deepEqual(footerParts({ traced: 2, calculated: 0, unchecked: 0 }), [{ kind: 'books', label: '2 from your books' }]);
  assert.deepEqual(footerParts({}), []);
});

test('a tile value is matched to its traced figure', async () => {
  const { figureForText } = await import('./figureLinks.js');
  const list = [{ text: '3,408,829.31', source: {} }, { text: '10.5%', source: {} }];
  assert.equal(figureForText(list, 'AED 3,408,829.31').text, '3,408,829.31');
  assert.equal(figureForText(list, '10.5 %').text, '10.5%');
  assert.equal(figureForText(list, 'AED 99'), null);
  assert.equal(figureForText(null, 'AED 99'), null);
});
