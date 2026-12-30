import { test } from 'node:test';
import assert from 'node:assert/strict';
import { liveEngineMessage, liveOffText, obsUrls } from '../../ui/screens/live-model.ts';

test('obsUrls lists the OBS browser-source URLs', () => {
  assert.deepEqual(obsUrls(), [
    { label: 'Credits overlay', url: 'http://127.0.0.1:4790/overlay' },
    { label: 'Chat', url: 'http://127.0.0.1:4790/chat' },
    { label: 'Stream: facecam', url: 'http://127.0.0.1:4790/stream?scene=facecam' },
    { label: 'Stream: gameplay', url: 'http://127.0.0.1:4790/stream?scene=gameplay' },
    { label: 'Stream: Words on Stream', url: 'http://127.0.0.1:4790/stream?scene=wos' },
  ]);
});

test('liveEngineMessage is null only while the live engine runs', () => {
  assert.equal(liveEngineMessage([{ name: 'live', state: 'running' }]), null);
  assert.equal(liveEngineMessage([{ name: 'clip', state: 'running' }, { name: 'live', state: 'running' }]), null);
  assert.match(liveEngineMessage([{ name: 'live', state: 'crashed', reason: 'boom' }])!, /^The live engine is not running/);
  assert.match(liveEngineMessage([{ name: 'live', state: 'starting' }])!, /^The live engine is not running/);
  assert.match(liveEngineMessage([])!, /^The live engine is not running/);
});

test('liveOffText: null when streams is on, else says where Live runs', () => {
  assert.equal(liveOffText(true, 'OTHER', 'ME'), null);
  assert.equal(liveOffText(false, 'other', 'ME'), 'Live runs on OTHER. Switch streams on in Settings → This PC to run it here.');
  assert.equal(liveOffText(false, '', 'ME'), 'Streams is off on this PC. Switch it on in Settings → This PC.');
  assert.equal(liveOffText(false, 'me', 'ME'), 'Streams is off on this PC. Switch it on in Settings → This PC.');
});
