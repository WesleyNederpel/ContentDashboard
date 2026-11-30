import { test } from 'node:test';
import assert from 'node:assert/strict';
import { isStopMessage } from '../src/ipc.ts';

test('the shell sends {type:"stop"} and the old supervisor {type:"shutdown"}', () => {
  assert.equal(isStopMessage({ type: 'stop' }), true);
  assert.equal(isStopMessage({ type: 'shutdown' }), true);
});

test('other messages are not stop messages', () => {
  assert.equal(isStopMessage({ type: 'ping' }), false);
  assert.equal(isStopMessage('stop'), false);
  assert.equal(isStopMessage(null), false);
});
