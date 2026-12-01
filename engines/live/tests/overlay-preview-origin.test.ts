import { test } from 'node:test';
import assert from 'node:assert/strict';
import { acceptsPreview } from '../web/overlay/safety.ts';

const own = 'http://127.0.0.1:4790';

test('same origin is accepted (the /paneel page)', () => {
  assert.equal(acceptsPreview(own, false, own), true);
});

test("origin 'null' is accepted only from the parent frame (the app's file:// renderer)", () => {
  assert.equal(acceptsPreview('null', true, own), true);
  assert.equal(acceptsPreview('null', false, own), false);
});

test('any other origin is refused, parent or not', () => {
  assert.equal(acceptsPreview('https://evil.example', true, own), false);
  assert.equal(acceptsPreview('https://evil.example', false, own), false);
  assert.equal(acceptsPreview('', true, own), false);
});
