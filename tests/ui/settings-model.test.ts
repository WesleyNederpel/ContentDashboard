import { test } from 'node:test';
import assert from 'node:assert/strict';
import { browserBody, clipFolderText, discordView, donolinkView, keyBody, keyForm, streamerUpdate, KEY_PLATFORMS } from '../../ui/screens/settings-model.ts';

const fake = 'fake-secret-value-123';

test('the key platforms and their fields follow the old KEYS table', () => {
  assert.deepEqual(KEY_PLATFORMS, ['twitch', 'youtube', 'tiktok', 'instagram', 'discord']);
  const names = (p: (typeof KEY_PLATFORMS)[number]) => keyForm(p, {}).fields.map((f) => f.name);
  assert.deepEqual(names('tiktok'), ['client_key', 'client_secret']);
  assert.deepEqual(names('youtube'), ['api_key', 'handle', 'client_id', 'client_secret']);
  assert.deepEqual(names('instagram'), ['app_secret', 'token', 'account_id']);
  assert.deepEqual(names('twitch'), ['client_id', 'client_secret', 'login']);
  assert.deepEqual(names('discord'), ['token', 'channel_id', 'user_id']);
});

test('secrets are password inputs, names and handles are text', () => {
  const type = (p: Parameters<typeof keyForm>[0], n: string) => keyForm(p, {}).fields.find((f) => f.name === n)?.type;
  assert.equal(type('tiktok', 'client_secret'), 'password');
  assert.equal(type('youtube', 'api_key'), 'password');
  assert.equal(type('youtube', 'handle'), 'text');
  assert.equal(type('twitch', 'login'), 'text');
  assert.equal(type('discord', 'token'), 'password');
  assert.equal(type('discord', 'channel_id'), 'text');
  assert.equal(type('instagram', 'token'), 'password');
});

test('keyForm never puts a stored value into a field, even if the answer holds one', () => {
  const status = { connected: true, has_app: true, client_key: fake, client_secret: fake, api_key: fake, token: fake, has_token: true, channel: true, user: true };
  for (const p of KEY_PLATFORMS) {
    const form = keyForm(p, status);
    for (const f of form.fields) assert.equal(f.value, '', `${p}.${f.name}`);
    assert.equal(JSON.stringify(form).includes(fake), false, p);
  }
});

test('a set field says "saved" in its placeholder, an unset one is blank', () => {
  const set = keyForm('twitch', { connected: true });
  assert.ok(set.fields.every((f) => f.placeholder === 'saved'));
  assert.equal(set.status.text, 'connected');
  const none = keyForm('twitch', { connected: false });
  assert.ok(none.fields.every((f) => f.placeholder === ''));
  assert.equal(none.status.text, 'not connected');
  const dc = keyForm('discord', { has_token: true, channel: false, user: true });
  assert.deepEqual(dc.fields.map((f) => f.placeholder), ['saved', '', 'saved']);
  const tt = keyForm('tiktok', { connected: false, has_app: true });
  assert.ok(tt.fields.every((f) => f.placeholder === 'saved'));
});

test('saved placeholders only on fields known to be set (youtube, instagram)', () => {
  const ph = (p: Parameters<typeof keyForm>[0], st: object) => Object.fromEntries(keyForm(p, st).fields.map((f) => [f.name, f.placeholder]));
  assert.deepEqual(ph('youtube', { connected: true, analytics: 'not set up' }), { api_key: 'saved', handle: 'saved', client_id: '', client_secret: '' });
  assert.deepEqual(ph('youtube', { connected: true, analytics: 'needs login' }), { api_key: 'saved', handle: 'saved', client_id: 'saved', client_secret: 'saved' });
  assert.deepEqual(ph('youtube', { connected: false, analytics: 'not set up' }), { api_key: '', handle: '', client_id: '', client_secret: '' });
  assert.deepEqual(ph('instagram', { connected: true, has_app: true }), { app_secret: 'saved', token: 'saved', account_id: '' });
  assert.deepEqual(ph('instagram', { connected: false, has_app: false }), { app_secret: '', token: '', account_id: '' });
});

test('login buttons: TikTok needs the app saved, YouTube needs the Google client', () => {
  assert.equal(keyForm('tiktok', { has_app: true }).login?.enabled, true);
  assert.equal(keyForm('tiktok', {}).login?.enabled, false);
  assert.equal(keyForm('tiktok', {}).login?.url, 'http://localhost:8765/tiktok/login');
  assert.equal(keyForm('youtube', { analytics: 'not connected' }).login?.enabled, true);
  assert.equal(keyForm('youtube', { analytics: 'not set up' }).login?.enabled, false);
  assert.equal(keyForm('youtube', {}).login?.enabled, false);
  assert.equal(keyForm('youtube', {}).login?.url, 'http://localhost:8765/youtube/login');
  assert.equal(keyForm('twitch', {}).login, undefined);
});

test('youtube shows its retention and upload logins', () => {
  const lines = keyForm('youtube', { connected: true, analytics: 'needs login', upload: 'connected' }).extra;
  assert.deepEqual(lines, ['Retention: log in again with Google', 'Uploads: connected']);
});

test('the save routes', () => {
  assert.equal(keyForm('tiktok', {}).route, '/api/settings/tiktok');
  assert.equal(keyForm('discord', {}).route, '/api/settings/discord');
});

test('keyBody sends only the fields the user filled, trimmed', () => {
  assert.deepEqual(keyBody({ client_id: ' abc ', client_secret: '', login: '   ' }), { client_id: 'abc' });
  assert.deepEqual(keyBody({ a: '', b: '' }), {});
});

test('discordView: status tone, on switch and the test button', () => {
  assert.deepEqual(discordView({ on: true, status: 'connected', has_token: true, channel: true, user: true }), { status: 'connected', tone: 'ok', on: true, canTest: true });
  assert.equal(discordView({ on: true, status: 'connecting' }).tone, 'ok');
  assert.equal(discordView({ on: false, status: 'off' }).tone, 'bad');
  assert.equal(discordView({ on: false, status: 'off' }).canTest, false);
  assert.equal(discordView(null).status, 'unknown');
});

test('browserBody: on flag plus only the filled handles', () => {
  assert.deepEqual(browserBody(true, ' @me ', ''), { on: true, tiktok: '@me' });
  assert.deepEqual(browserBody(false, '', ' Chan '), { on: false, youtube: 'Chan' });
  assert.deepEqual(browserBody(false, '', ''), { on: false });
});

test('donolinkView: label, tone, key form and remove by state', () => {
  assert.deepEqual(donolinkView('not_configured', null), { label: 'Not set up', tone: 'off', detail: null, showForm: true, canRemove: false });
  const ok = donolinkView('connected', { name: 'Wes' });
  assert.equal(ok.label, 'Linked as Wes');
  assert.equal(ok.tone, 'ok');
  assert.equal(ok.showForm, false);
  assert.equal(ok.canRemove, true);
  assert.equal(donolinkView('invalid_key', null).showForm, true);
  assert.equal(donolinkView('missing_scopes', { missingScopes: ['a', 'b'] }).label, 'Key is missing permissions: a, b');
  assert.equal(donolinkView('expiring', { daysLeft: 1 }).label, 'Key expires in 1 day');
  assert.equal(donolinkView(undefined, null).label, 'Unknown');
  // key prefix and expiry date come from the live panel's model
  assert.match(donolinkView('connected', { name: 'Wes', keyPrefix: 'dl_ab…', expiresAt: '2026-12-06T12:00:00Z' }).detail ?? '', /^Key dl_ab… expires on 6 dec 2026$/);
  assert.equal(donolinkView('connected', { keyPrefix: 'dl_ab…' }).detail, 'Key dl_ab…');
});

test('clipFolderText maps the folder check reasons', () => {
  assert.match(clipFolderText({ ok: false, reason: 'missing' }), /does not exist/);
  assert.match(clipFolderText({ ok: false, reason: 'no_clipeditor' }), /CLAUDE\.md/);
  assert.equal(clipFolderText({ ok: false, reason: 'cancelled' }), '');
  assert.match(clipFolderText({ ok: true }), /restart/i);
});

test('the streamer record changes only when the switch really applied', () => {
  assert.deepEqual(streamerUpdate({ applied: true }, true), { streamer: true });
  assert.deepEqual(streamerUpdate({ applied: true }, false), { streamer: false });
  assert.equal(streamerUpdate({ applied: false, reason: 'live' }, false), null, 'a switch-off waiting for the stream keeps the record');
  assert.equal(streamerUpdate({ applied: false, reason: 'bad_sender' }, true), null);
});
