import { test } from 'node:test';
import assert from 'node:assert/strict';
import { isAuthUrl, isExternalBrowserUrl, isPanelFrameUrl, isTwitchVodUrl } from '../../shell/external-links.ts';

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

test('the clip engine login pages open in the browser, its API does not', () => {
  assert.equal(isAuthUrl('http://localhost:8765/tiktok/login'), true);
  assert.equal(isAuthUrl('http://localhost:8765/youtube/login'), true);
  for (const bad of [
    'http://localhost:8765/api/settings',
    'http://localhost:8765/tiktok/callback',
    'http://localhost:8765/tiktok/loginx',
    'http://127.0.0.1:8765/tiktok/login',
    'https://localhost:8765/tiktok/login',
    'http://localhost:8765@evil.example/tiktok/login',
    'http://localhost:8766/tiktok/login',
  ]) assert.equal(isAuthUrl(bad), false, bad);
});

test('only Twitch VOD pages may open in the browser besides the logins', () => {
  assert.equal(isTwitchVodUrl('https://www.twitch.tv/videos/123'), true);
  assert.equal(isTwitchVodUrl('https://www.twitch.tv/videos/123?t=1h2m3s'), true);
  assert.equal(isTwitchVodUrl('https://twitch.tv/videos/123'), true);
  for (const bad of [
    'http://www.twitch.tv/videos/123',
    'https://www.twitch.tv/somechannel',
    'https://www.twitch.tv/videos/abc',
    'https://www.twitch.tv.evil.example/videos/123',
    'https://evil.example/www.twitch.tv/videos/123',
    'https://user@www.twitch.tv/videos/123',
    'file:///C:/x',
    '',
  ]) assert.equal(isTwitchVodUrl(bad), false, bad);
});

test('any plain http(s) link opens in the system browser; everything else is refused', () => {
  for (const ok of ['https://www.youtube.com/watch?v=1', 'http://example.com/a', 'https://www.twitch.tv/videos/1?t=1h2m3s', 'HTTPS://Example.com/']) assert.equal(isExternalBrowserUrl(ok), true, ok);
  for (const bad of [
    'javascript:alert(1)',
    'file:///C:/Windows/notepad.exe',
    'data:text/html,<b>x</b>',
    'vbscript:x',
    'https://user:pw@example.com/',
    'https://user@example.com/',
    'not a url',
    '',
    '//example.com/x',
  ])
    assert.equal(isExternalBrowserUrl(bad), false, bad);
});
