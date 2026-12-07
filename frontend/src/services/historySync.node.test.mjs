// Run: node --test src/services/historySync.node.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { mergeServerSessions, serverTitle } from './historySync.js';

const A = '11111111-1111-4111-8111-111111111111';
const B = '22222222-2222-4222-8222-222222222222';
const C = '33333333-3333-4333-8333-333333333333';
const NOW = Date.parse('2026-12-07T12:00:00Z');

const server = (id, updated, extra = {}) => ({
  id, name: 'New Chat', organization_id: 5, organization_ids: [5], updated_at: updated, message_count: 2, ...extra,
});

test('a chat made on another device appears, titled by the server', () => {
  const out = mergeServerSessions([], [server(A, '2026-12-07T10:00:00Z', { name: 'Q3 VAT' })], { now: NOW });
  assert.equal(out.length, 1);
  assert.equal(out[0].id, A);
  assert.equal(out[0].sessionId, A);
  assert.equal(out[0].title, 'Q3 VAT');
  assert.deepEqual(out[0].organizationIds, [5]);
});

test('a cached chat keeps its id, transcript and pin, and takes the server title', () => {
  const cached = { id: 1700, sessionId: A, title: 'what is my vat', conversation: [{ role: 'user' }], isPinned: true,
    timestamp: '2026-12-07T09:00:00Z' };
  const [e] = mergeServerSessions([cached], [server(A, '2026-12-07T10:00:00Z', { name: 'VAT due' })], { now: NOW });
  assert.equal(e.id, 1700);
  assert.equal(e.title, 'VAT due');
  assert.equal(e.isPinned, true);
  assert.equal(e.conversation.length, 1);
  assert.equal(e.timestamp, '2026-12-07T10:00:00Z'); // newer activity elsewhere moves it up
});

test('the default server name never overwrites a local title', () => {
  const cached = { id: 1, sessionId: A, title: 'my title', timestamp: '2026-12-07T09:00:00Z' };
  const [e] = mergeServerSessions([cached], [server(A, '2026-12-07T09:00:00Z')], { now: NOW });
  assert.equal(e.title, 'my title');
  assert.equal(serverTitle({ name: ' New Chat ' }), '');
});

test('on the last page, a chat deleted on another device is dropped', () => {
  const cached = [{ id: 1, sessionId: B, title: 'gone', timestamp: '2026-12-06T09:00:00Z' }];
  const out = mergeServerSessions(cached, [server(A, '2026-12-07T10:00:00Z')], { prune: true, complete: true, now: NOW });
  assert.deepEqual(out.map((e) => e.sessionId), [A]);
});

test('with more pages, an older cached chat stays until its page loads', () => {
  const cached = [{ id: 1, sessionId: B, title: 'older', timestamp: '2026-11-01T09:00:00Z' }];
  const out = mergeServerSessions(cached, [server(A, '2026-12-07T10:00:00Z')], { prune: true, complete: false, now: NOW });
  assert.deepEqual(out.map((e) => e.sessionId), [A, B]);
});

test('a chat sent seconds ago survives a list that does not have it yet', () => {
  const cached = [{ id: 1, sessionId: C, title: 'just now', timestamp: new Date(NOW - 10_000).toISOString() }];
  const out = mergeServerSessions(cached, [], { prune: true, complete: true, now: NOW });
  assert.equal(out.length, 1);
});

test('local-only chats from before server threads are kept', () => {
  const cached = [{ id: 1, sessionId: 'chat-1700000000000', title: 'old', timestamp: '2026-10-01T09:00:00Z' }];
  const out = mergeServerSessions(cached, [], { prune: true, complete: true, now: NOW });
  assert.equal(out.length, 1);
});

test('a chat deleted in this browser is not brought back', () => {
  const out = mergeServerSessions([], [server(A, '2026-12-07T10:00:00Z')], { deleted: new Set([A]), now: NOW });
  assert.equal(out.length, 0);
});

test('newest first', () => {
  const out = mergeServerSessions([], [server(A, '2026-12-01T10:00:00Z'), server(B, '2026-12-05T10:00:00Z')], { now: NOW });
  assert.deepEqual(out.map((e) => e.sessionId), [B, A]);
});

test('an untitled chat from another device is listed by its first question', () => {
  const [e] = mergeServerSessions([], [server(A, '2026-12-07T10:00:00Z', { first_question: 'What is my VAT payable for Q3 2026 across all orgs?' })], { now: NOW });
  assert.equal(e.title, 'What is my VAT payable for Q3 2026 across all orgs'.slice(0, 50));
});
