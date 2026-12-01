import { test } from 'node:test';
import assert from 'node:assert/strict';
import { liveEngineMessage, obsUrls } from '../../ui/screens/live-model.ts';

test('obsUrls lists the two OBS browser-source URLs, unchanged', () => {
  assert.deepEqual(obsUrls(), [
    { label: 'Credits overlay', url: 'http://127.0.0.1:4790/overlay' },
    { label: 'Chat', url: 'http://127.0.0.1:4790/chat' },
  ]);
});

test('liveEngineMessage is null only while the live engine runs', () => {
  assert.equal(liveEngineMessage([{ name: 'live', state: 'running' }]), null);
  assert.equal(liveEngineMessage([{ name: 'clip', state: 'running' }, { name: 'live', state: 'running' }]), null);
  assert.match(liveEngineMessage([{ name: 'live', state: 'crashed', reason: 'boom' }])!, /^The live engine is not running/);
  assert.match(liveEngineMessage([{ name: 'live', state: 'starting' }])!, /^The live engine is not running/);
  assert.match(liveEngineMessage([])!, /^The live engine is not running/);
});
