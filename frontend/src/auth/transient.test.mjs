import test from 'node:test';
import assert from 'node:assert/strict';
import { createFailureGate, isTransient, loadWithRetry } from './transient.mjs';

test('outages are transient, answers are not', () => {
  assert.equal(isTransient({ status: 502 }), true);
  assert.equal(isTransient({ status: 0 }), true);
  assert.equal(isTransient(new TypeError('Failed to fetch')), true);
  for (const status of [401, 403, 404]) assert.equal(isTransient({ status }), false);
});

test('an outage is shown only after three failures in a row', () => {
  const gate = createFailureGate(3);
  assert.equal(gate.fail({ status: 502 }), false);
  assert.equal(gate.fail({ status: 502 }), false);
  assert.equal(gate.fail({ status: 502 }), true);
});

test('a success in between starts the count again', () => {
  const gate = createFailureGate(3);
  gate.fail({ status: 502 });
  gate.fail({ status: 502 });
  gate.ok();
  assert.equal(gate.fail({ status: 502 }), false);
});

test('a 403 or 401 is shown at once', () => {
  const gate = createFailureGate(3);
  assert.equal(gate.fail({ status: 403 }), true);
  assert.equal(gate.fail({ status: 401 }), true);
});

test('loadWithRetry rides out a short outage and then succeeds', async () => {
  let calls = 0;
  const result = await loadWithRetry(async () => { calls += 1; if (calls < 3) throw { status: 502 }; return 'ok'; },
    { sleep: async () => {} });
  assert.equal(result, 'ok');
  assert.equal(calls, 3);
});

test('loadWithRetry gives up after the retries and throws an answer at once', async () => {
  let calls = 0;
  await assert.rejects(loadWithRetry(async () => { calls += 1; throw { status: 502 }; }, { sleep: async () => {} }));
  assert.equal(calls, 3);
  calls = 0;
  await assert.rejects(loadWithRetry(async () => { calls += 1; throw { status: 403 }; }, { sleep: async () => {} }));
  assert.equal(calls, 1);
});
