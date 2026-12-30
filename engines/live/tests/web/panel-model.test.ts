import { test } from 'node:test';
import assert from 'node:assert/strict';
import { connectLabel, donolinkDetail, donolinkShowsKeyForm, donolinkDot, donolinkLabel, donationsNote, formatDate, formatDateTime, moveItem, originLabel, playMessage, parseExcluded, sessionLine, previewScale, sectionLabel, tabFromHash, twitchDetail, twitchLabel, youtubeLabel, TABS, TAB_LABELS, fieldLabel } from '../../web/panel/model.ts';
import { ApiError, getJson, sendJson } from '../../web/panel/api.ts';
import type { SectionKey } from '../../src/domain/settings.ts';
import type { SessionOrigin } from '../../src/domain/types.ts';
import type { SessionSummary } from '../../src/domain/summary.ts';
import type { AppStatus } from '../../src/status.ts';
import type { DonoLinkInfo, DonoLinkState } from '../../src/donolink/link.ts';

const TWITCH: AppStatus['twitch'][] = ['connected', 'connecting', 'needs_login', 'not_configured', 'error'];
const YOUTUBE: AppStatus['youtube'][] = ['connected', 'idle', 'needs_login', 'not_configured', 'error'];

test('every Twitch and YouTube status has an English label without — or –', () => {
  for (const s of TWITCH) assert.match(twitchLabel(s), /^[^—–]+$/, s);
  for (const s of YOUTUBE) assert.match(youtubeLabel(s), /^[^—–]+$/, s);
  assert.equal(twitchLabel('connected'), 'Connected');
  assert.equal(twitchLabel('connecting'), 'Connecting...');
  assert.equal(twitchLabel('needs_login'), 'Needs reconnecting');
  assert.equal(twitchLabel('not_configured'), 'Not set up');
  assert.equal(twitchLabel('error'), 'Error (see logs)');
  assert.equal(youtubeLabel('connected'), 'Live chat connected');
  assert.equal(youtubeLabel('idle'), 'Linked, not live');
  assert.equal(youtubeLabel('needs_login'), 'Needs reconnecting');
  assert.equal(youtubeLabel('not_configured'), 'Not set up');
  assert.equal(youtubeLabel('error'), 'Error (see logs)');
});

test('connectLabel', () => {
  assert.equal(connectLabel('not_configured'), 'Connect');
  assert.equal(connectLabel('needs_login'), 'Connect');
  for (const s of ['connected', 'connecting', 'idle', 'error'] as const) assert.equal(connectLabel(s), 'Reconnect');
});

test('formatDateTime gives Dutch weekday and month in Amsterdam time', () => {
  assert.equal(formatDateTime('2026-11-19T20:36:00.000Z'), 'do 19 nov 21:36');
  // summer time (UTC+2), single digit day, midnight shown as 00
  assert.equal(formatDateTime('2026-03-31T22:05:00.000Z'), 'wo 1 apr 00:05');
  assert.equal(formatDateTime('2026-09-02T10:00:00.000Z'), 'wo 2 sep 12:00');
});

function fakeFetch(res: { status: number; body: string; type?: string }): typeof fetch {
  return (async () => new Response(res.body, { status: res.status, headers: { 'content-type': res.type ?? 'application/json' } })) as typeof fetch;
}

test('getJson parses JSON and throws ApiError when the app is unreachable', async () => {
  assert.deepEqual(await getJson('/api/status', fakeFetch({ status: 200, body: '{"a":1}' })), { a: 1 });
  const down = (async () => {
    throw new TypeError('fetch failed');
  }) as typeof fetch;
  await assert.rejects(getJson('/api/status', down), (e: unknown) => e instanceof ApiError && e.message === 'The live engine is not reachable.');
  await assert.rejects(sendJson('PUT', '/api/settings', {}, down), (e: unknown) => e instanceof ApiError && e.message === 'The live engine is not reachable.');
});

test('sendJson sends a JSON body and returns status and data', async () => {
  let seen: { init?: RequestInit; url?: string } = {};
  const f = (async (url: string, init?: RequestInit) => {
    seen = { url, init };
    return new Response('{"ok":true}', { status: 200, headers: { 'content-type': 'application/json' } });
  }) as unknown as typeof fetch;
  const r = await sendJson('PUT', '/api/settings', { a: 1 }, f);
  assert.deepEqual(r, { status: 200, data: { ok: true } });
  assert.equal(seen.url, '/api/settings');
  assert.equal(seen.init?.method, 'PUT');
  assert.equal(seen.init?.body, '{"a":1}');
  assert.equal((seen.init?.headers as Record<string, string>)['content-type'], 'application/json');
  await sendJson('POST', '/api/test/data', undefined, f);
  assert.equal(seen.init?.body, undefined);
});

test('sendJson tolerates a plain-text error body as { error: text }', async () => {
  const r = await sendJson<{ error: string }>('POST', '/api/x', {}, fakeFetch({ status: 403, body: 'Niet toegestaan', type: 'text/plain' }));
  assert.deepEqual(r, { status: 403, data: { error: 'Niet toegestaan' } });
  const empty = await sendJson('POST', '/api/x', {}, fakeFetch({ status: 200, body: '', type: 'text/plain' }));
  assert.deepEqual(empty, { status: 200, data: null });
});

test('getJson throws ApiError with the server message on a non-OK status', async () => {
  await assert.rejects(
    getJson('/api/status', fakeFetch({ status: 500, body: 'Er ging iets mis', type: 'text/plain' })),
    (e: unknown) => e instanceof ApiError && e.message === 'Er ging iets mis',
  );
});

test('formatDateTime returns an invalid date as given', () => {
  assert.equal(formatDateTime('niet-een-datum'), 'niet-een-datum');
  assert.equal(formatDateTime(''), '');
});

test('tabFromHash maps known tabs and falls back to status', () => {
  assert.equal(tabFromHash('#vormgeving'), 'vormgeving');
  assert.equal(tabFromHash('testen'), 'testen');
  assert.equal(tabFromHash(''), 'status');
  assert.equal(tabFromHash('#onbekend'), 'status');
});

test('moveItem moves down, up, and ignores bad indexes', () => {
  const list = ['a', 'b', 'c', 'd'];
  assert.deepEqual(moveItem(list, 0, 2), ['b', 'c', 'a', 'd']);
  assert.deepEqual(moveItem(list, 3, 1), ['a', 'd', 'b', 'c']);
  assert.deepEqual(list, ['a', 'b', 'c', 'd']);
  for (const [f, t] of [[-1, 2], [0, 4], [4, 0], [1, -1], [1.5, 2]] as const) {
    const out = moveItem(list, f, t);
    assert.deepEqual(out, list);
    assert.notEqual(out, list);
  }
  assert.deepEqual(moveItem(list, 2, 2), list);
});

test('parseExcluded normalizes @Name, commas, spaces and duplicates', () => {
  assert.deepEqual(parseExcluded('@Foo, bar\n  BAZ \n\nfoo,,@bar'), ['foo', 'bar', 'baz']);
  assert.deepEqual(parseExcluded(''), []);
  assert.deepEqual(parseExcluded('a\r\nb'), ['a', 'b']);
});

test('sectionLabel covers every SectionKey', () => {
  const keys: SectionKey[] = ['chatters', 'subs', 'giftsubs', 'bits', 'donations', 'followers'];
  assert.deepEqual(keys.map(sectionLabel), [
    'Most active chatters', 'Newest subs', 'Gift sub supporters', 'Bit donors', 'Donors (DonoLink)', 'New followers',
  ]);
});

test('twitchDetail adds the re-link hint only when connected without the followers scope', () => {
  assert.equal(twitchDetail('wesleynederpel', 'connected', false), 'Logged in as wesleynederpel. Reconnect to get New followers.');
  assert.equal(twitchDetail('wesleynederpel', 'connected', true), 'Logged in as wesleynederpel');
  assert.equal(twitchDetail('wesleynederpel', 'needs_login', false), 'Logged in as wesleynederpel');
  assert.equal(twitchDetail(null, 'needs_login', false), null);
});

test('previewScale scales the 1920 wide overlay to the container and never goes below 0.1', () => {
  assert.equal(previewScale(960), 0.5);
  assert.equal(previewScale(1920), 1);
  assert.equal(previewScale(0), 0.1);
  assert.equal(previewScale(-5), 0.1);
  assert.equal(previewScale(100), 0.1);
});

test('originLabel covers every origin', () => {
  const origins: SessionOrigin[] = ['stream_online', 'implicit', 'manual', 'test'];
  assert.deepEqual(origins.map(originLabel), ['Stream', 'Automatic (before live)', 'Manual', 'Test']);
});

test('sessionLine formats closed and open sessions with nl-NL numbers and no — or –', () => {
  const base: SessionSummary = {
    id: 1,
    startedAt: '2026-11-19T19:00:00.000Z',
    endedAt: '2026-11-19T22:41:00.000Z',
    origin: 'stream_online',
    chatters: 37,
    messages: 900,
    subs: 4,
    giftsubs: 10,
    bits: 5300,
  };
  const closed = sessionLine(base);
  assert.equal(closed, 'do 19 nov 20:00 - 23:41 · 37 chatters · 4 Subs · 10 Giftsubs · 5.300 Bits');
  const open = sessionLine({ ...base, endedAt: null });
  assert.equal(open, 'do 19 nov 20:00 - now · 37 chatters · 4 Subs · 10 Giftsubs · 5.300 Bits');
  assert.doesNotMatch(closed + open, /[—–]/);
});

test('playMessage for ok, for each reason with a message, and without a message', () => {
  assert.equal(playMessage({ ok: true }), 'The test credits are now playing in OBS.');
  const reasons = ['live', 'noOverlay', 'notActive', 'busy', 'streaming', 'timeout'] as const;
  for (const reason of reasons) {
    assert.equal(playMessage({ ok: false, reason, message: `Bericht ${reason}` }), `Bericht ${reason}`);
  }
  assert.equal(playMessage({ ok: false, reason: 'timeout' }), 'Playing failed.');
  assert.equal(playMessage({ ok: false }), 'Playing failed.');
});

const dlInfo = (o: Partial<DonoLinkInfo> = {}): DonoLinkInfo => ({
  name: 'Wesley',
  keyPrefix: 'dl_live_123456789…',
  expiresAt: '2026-12-06T12:00:00.000Z',
  daysLeft: 20,
  missingScopes: [],
  ...o,
});

test('donolinkLabel has the English copy for every state, without — or –', () => {
  assert.equal(donolinkLabel('not_configured', null), 'Not set up');
  assert.equal(donolinkLabel('checking', null), 'Checking');
  assert.equal(donolinkLabel('connected', dlInfo()), 'Linked as Wesley');
  assert.equal(donolinkLabel('expiring', dlInfo({ daysLeft: 3 })), 'Key expires in 3 days');
  assert.equal(donolinkLabel('expiring', dlInfo({ daysLeft: 1 })), 'Key expires in 1 day');
  assert.equal(donolinkLabel('missing_scopes', dlInfo({ missingScopes: ['donations:read'] })), 'Key is missing permissions: donations:read');
  assert.equal(donolinkLabel('invalid_key', null), 'Key invalid or expired');
  assert.equal(donolinkLabel('error', null), 'DonoLink unreachable');
  const states: DonoLinkState[] = ['not_configured', 'checking', 'connected', 'expiring', 'missing_scopes', 'invalid_key', 'error'];
  for (const s of states) assert.match(donolinkLabel(s, dlInfo({ daysLeft: 2, missingScopes: ['a'] })), /^[^—–]+$/, s);
});

test('donolinkLabel says the key expires today when no days are left', () => {
  assert.equal(donolinkLabel('expiring', dlInfo({ daysLeft: 0 })), 'Key expires today');
  assert.equal(donolinkLabel('expiring', dlInfo({ daysLeft: -1 })), 'Key expires today');
});

test('donolinkShowsKeyForm: the key form shows when a key is needed and while it is expiring', () => {
  for (const s of ['not_configured', 'invalid_key', 'missing_scopes', 'expiring'] as const) assert.equal(donolinkShowsKeyForm(s), true, s);
  for (const s of ['checking', 'connected', 'error'] as const) assert.equal(donolinkShowsKeyForm(s), false, s);
});

test('donolinkDot', () => {
  assert.equal(donolinkDot('connected'), 'ok');
  assert.equal(donolinkDot('expiring'), 'warn');
  assert.equal(donolinkDot('checking'), 'warn');
  assert.equal(donolinkDot('not_configured'), 'off');
  for (const s of ['missing_scopes', 'invalid_key', 'error'] as const) assert.equal(donolinkDot(s), 'bad', s);
});

test('formatDate gives day, month and year only', () => {
  assert.equal(formatDate('2026-12-06T12:00:00.000Z'), '6 dec 2026');
  assert.equal(formatDate('nope'), 'nope');
});

test('donolinkDetail shows the key prefix and expiry', () => {
  assert.equal(donolinkDetail(dlInfo()), 'Key dl_live_123456789… expires on 6 dec 2026');
  assert.equal(donolinkDetail(dlInfo({ expiresAt: null })), 'Key dl_live_123456789…');
  assert.equal(donolinkDetail(null), null);
  assert.equal(donolinkDetail(dlInfo({ keyPrefix: null })), null);
});

test('donationsNote only appears when DonoLink is not configured', () => {
  assert.equal(donationsNote('not_configured'), 'Only works once DonoLink is linked (Status).');
  for (const s of ['checking', 'connected', 'expiring', 'missing_scopes', 'invalid_key', 'error'] as const) {
    assert.equal(donationsNote(s), null, s);
  }
  assert.equal(donationsNote(null), null);
});

test('tab labels are English', () => {
  assert.deepEqual(TABS.map((t) => TAB_LABELS[t]), ['Status', 'Credits', 'Style', 'Goals', 'Data', 'Test']);
});

test('fieldLabel gives English names for every settings field', () => {
  assert.equal(fieldLabel('openingTitle'), 'Opening title');
  assert.equal(fieldLabel('includeGiftedInSubs'), 'Include gift sub recipients in the Subs list');
  assert.equal(fieldLabel('extraExcluded'), 'Extra excluded accounts');
});
