import { test } from 'node:test';
import assert from 'node:assert/strict';
import { engineCardText } from '../../ui/engine-labels.ts';

test('states get readable labels', () => {
  assert.equal(engineCardText({ name: 'live', state: 'running' }).label, 'Running');
  assert.equal(engineCardText({ name: 'live', state: 'starting' }).label, 'Starting');
  assert.equal(engineCardText({ name: 'live', state: 'off' }).label, 'Off');
  assert.equal(engineCardText({ name: 'live', state: 'crashed' }).label, 'Crashed');
  assert.equal(engineCardText({ name: 'live', state: 'port_in_use' }).label, 'Port in use');
  assert.equal(engineCardText({ name: 'live', state: 'missing_runtime' }).label, 'Runtime missing');
});

test('the card has a title per engine and passes the reason through', () => {
  const c = engineCardText({ name: 'live', state: 'crashed', reason: 'exit code 1' });
  assert.equal(c.title, 'Live engine');
  assert.equal(c.reason, 'exit code 1');
  assert.equal(engineCardText({ name: 'live', state: 'running' }).reason, '');
  assert.equal(engineCardText({ name: 'clip', state: 'off' }).title, 'Clip engine');
});

test('only a running live engine can show the panel', () => {
  assert.equal(engineCardText({ name: 'live', state: 'running' }).ok, true);
  assert.equal(engineCardText({ name: 'live', state: 'starting' }).ok, false);
});
