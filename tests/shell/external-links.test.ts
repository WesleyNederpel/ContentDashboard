import { test } from 'node:test';
import assert from 'node:assert/strict';
import { isAuthUrl, isPanelFrameUrl } from '../../shell/external-links.ts';

test('only /auth/ URLs of the live engine may open in the browser', () => {
  assert.equal(isAuthUrl('http://127.0.0.1:4790/auth/twitch'), true);
  assert.equal(isAuthUrl('http://localhost:4790/auth/youtube'), true);
  for (const bad of [
    'http://127.0.0.1:4790/paneel',
    'http://127.0.0.1:4790/authx',
    'http://127.0.0.1:4791/auth/twitch',
    'https://127.0.0.1:4790/auth/twitch',
    'https://evil.example/auth/twitch',
    'http://127.0.0.1:4790@evil.example/auth/twitch',
    'file:///C:/Windows/system32/calc.exe',
    'javascript:alert(1)',
    'not a url',
    '',
  ]) assert.equal(isAuthUrl(bad), false, bad);
});

test('subframes may only navigate within the live engine origin', () => {
  assert.equal(isPanelFrameUrl('http://127.0.0.1:4790/paneel'), true);
  assert.equal(isPanelFrameUrl('http://127.0.0.1:4790/'), true);
  assert.equal(isPanelFrameUrl('http://localhost:4790/paneel'), false);
  assert.equal(isPanelFrameUrl('https://accounts.google.com/'), false);
  assert.equal(isPanelFrameUrl('http://127.0.0.1:4791/'), false);
  assert.equal(isPanelFrameUrl('about:blank'), false);
});
