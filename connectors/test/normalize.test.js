const test = require('node:test');
const assert = require('node:assert');
const { samePhone, buildMessage } = require('../shared/normalize');

test('samePhone matches national vs E.164 formats', () => {
  assert.ok(samePhone('3246530369', '+573246530369'));
  assert.ok(samePhone('+57 324 653 0369', '573246530369'));
});

test('samePhone rejects different or too-short numbers', () => {
  assert.ok(!samePhone('3246530368', '+573246530369'));
  assert.ok(!samePhone('12345', '12345'));
  assert.ok(!samePhone('', '+573246530369'));
});

test('buildMessage fills the envelope', () => {
  const m = buildMessage({ platform: 'sms', sender: { id: 'x' }, content: { type: 'text', body: 'hi' } });
  assert.match(m.id, /^[0-9a-f-]{36}$/);
  assert.strictEqual(m.group, null);
  assert.deepStrictEqual(m.metadata, {});
});
