const test = require('node:test');
const assert = require('node:assert');
const { requireWebhookSecret, secretMatches } = require('../shared/webhookAuth');

function call(mw, { query = {}, headers = {} } = {}) {
  const out = { status: 200, nextCalled: false };
  const req = { query, get: (h) => headers[h.toLowerCase()] };
  const res = { status(c) { out.status = c; return this; }, json() { return this; } };
  mw(req, res, () => { out.nextCalled = true; });
  return out;
}

test('secretMatches', () => {
  assert.ok(secretMatches('abc', 'abc'));
  assert.ok(!secretMatches('abd', 'abc'));
  assert.ok(!secretMatches('', 'abc'));
  assert.ok(!secretMatches('abc', ''));
});

test('webhook disabled (503) when the secret is not configured', (t) => {
  delete process.env.TEST_SECRET;
  t.mock.method(console, 'warn', () => {});
  const r = call(requireWebhookSecret('t', 'TEST_SECRET'), { query: { secret: 'anything' } });
  assert.strictEqual(r.status, 503);
  assert.ok(!r.nextCalled);
});

test('wrong or missing secret is rejected; right one via query or header passes', () => {
  process.env.TEST_SECRET = 's3cr3t';
  const mw = requireWebhookSecret('t', 'TEST_SECRET');
  assert.strictEqual(call(mw).status, 403);
  assert.strictEqual(call(mw, { query: { secret: 'nope' } }).status, 403);
  assert.ok(call(mw, { query: { secret: 's3cr3t' } }).nextCalled);
  assert.ok(call(mw, { headers: { 'x-webhook-secret': 's3cr3t' } }).nextCalled);
  delete process.env.TEST_SECRET;
});
