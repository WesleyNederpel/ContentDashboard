import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Store } from '../../src/db/store.ts';
import { DEFAULT_SETTINGS, loadSettings, type CreditsSettings } from '../../src/domain/settings.ts';
import { buildCredits, selectSnapshotSession } from '../../src/domain/snapshot.ts';
import { formatEuro } from '../../src/shared/format.ts';
import type { ChatCountRow, EventRow, Follower, PaidType, Person, SessionRow } from '../../src/domain/types.ts';

const NOW = new Date('2026-01-01T23:00:00.000Z');
const session: SessionRow = {
  id: 7,
  startedAt: new Date('2026-01-01T20:00:00.000Z'),
  endedAt: null,
  origin: 'stream_online',
  isTest: false,
};
const OWN = 'wesleynederpel';

const at = (min: number) => new Date(Date.UTC(2026, 0, 1, 20, min));
function person(login: string, name = login[0]!.toUpperCase() + login.slice(1)): Person {
  return { id: `id-${login}`, login, name };
}
function chat(login: string, count: number, lastMin = 0): ChatCountRow {
  const p = person(login);
  return { userId: p.id, login: p.login, name: p.name, count, firstAt: at(0), lastAt: at(lastMin) };
}
let ext = 0;
function ev(type: PaidType, user: Person | null, amount: number, min: number, extra: Partial<EventRow> = {}): EventRow {
  return {
    sessionId: 7,
    source: type === 'donation' ? 'donolink' : 'twitch',
    externalId: `e${ext++}`,
    type,
    user,
    amount,
    refundedCents: 0,
    gifted: false,
    currency: null,
    occurredAt: at(min),
    ...extra,
  };
}
function defaults(): CreditsSettings {
  return loadSettings(Store.open(':memory:'));
}
function build(
  over: { chat?: ChatCountRow[]; events?: EventRow[]; followers?: Follower[]; settings?: CreditsSettings; session?: SessionRow | null } = {},
) {
  return buildCredits({
    session: over.session === undefined ? session : over.session,
    chat: over.chat ?? [],
    events: over.events ?? [],
    followers: over.followers,
    settings: over.settings ?? defaults(),
    ownLogin: OWN,
    now: NOW,
  });
}
function rowsOf(p: ReturnType<typeof build>, key: string) {
  const s = p.sections.find((x) => x.key === key);
  assert.ok(s && 'rows' in s, `section ${key} missing`);
  return s.rows;
}

test('sections in fixed order, empty sections skipped, opening first and closing last', () => {
  const p = build({
    chat: [chat('anna', 3)],
    events: [ev('cheer', person('bob'), 100, 5), ev('sub', person('cara'), 1, 6)],
  });
  assert.deepEqual(
    p.sections.map((s) => s.key),
    ['opening', 'chatters', 'subs', 'bits', 'closing'],
  );
  assert.deepEqual(p.sections[0], {
    key: 'opening',
    title: 'BEDANKT VOOR HET KIJKEN!',
    subtitle: 'Fijn dat je erbij was.',
  });
  assert.deepEqual(p.sections.at(-1), {
    key: 'closing',
    title: 'TOT DE VOLGENDE STREAM!',
    subtitle: 'twitch.tv/wesleynederpel',
  });
  assert.equal(p.generatedAt, NOW.toISOString());
});

test('chatters: top 5 by count, bots/own channel/extraExcluded removed (case-insensitive)', () => {
  const settings = defaults();
  settings.extraExcluded = ['SpamUser'];
  const p = build({
    settings,
    chat: [
      chat('NightBot', 999),
      chat('wesleynederpel', 500),
      chat('spamuser', 400),
      chat('a', 245),
      chat('b', 198),
      chat('c', 100),
      chat('d', 50),
      chat('e', 10),
      chat('f', 1),
      chat('g', 1, 5),
    ],
  });
  assert.deepEqual(
    rowsOf(p, 'chatters').map((r) => [r.rank, r.name, r.detail]),
    [
      [1, 'A', '245 berichten'],
      [2, 'B', '198 berichten'],
      [3, 'C', '100 berichten'],
      [4, 'D', '50 berichten'],
      [5, 'E', '10 berichten'],
    ],
  );
});

test('tie goes to who reached the total first', () => {
  const p = build({
    chat: [chat('late', 10, 30), chat('early', 10, 5), chat('top', 11, 50)],
    events: [
      ev('cheer', person('slow'), 100, 40),
      ev('cheer', person('fast'), 60, 10),
      ev('cheer', person('fast'), 40, 12),
      ev('giftsub', person('g2'), 5, 20),
      ev('giftsub', person('g1'), 3, 8),
      ev('giftsub', person('g1'), 2, 9),
    ],
  });
  assert.deepEqual(rowsOf(p, 'chatters').map((r) => r.name), ['Top', 'Early', 'Late']);
  assert.deepEqual(rowsOf(p, 'bits').map((r) => r.name), ['Fast', 'Slow']);
  assert.deepEqual(rowsOf(p, 'giftsubs').map((r) => r.name), ['G1', 'G2']);
});

test('subs: newest first, each user once, no rank', () => {
  const anna = person('anna');
  const p = build({
    events: [
      ev('sub', anna, 1, 1),
      ev('sub', person('bob'), 1, 5),
      ev('resub', anna, 12, 9),
      ev('resub', person('cara'), 1, 3),
      ev('sub', person('wesleynederpel'), 1, 20),
      ev('cheer', person('dan'), 5, 30),
    ],
  });
  assert.deepEqual(rowsOf(p, 'subs'), [
    { name: 'Anna', detail: '12 maanden' },
    { name: 'Bob', detail: 'Nieuwe Sub' },
    { name: 'Cara', detail: '1 maand' },
  ]);
});

test('giftsubs: summed per gifter, Anoniem is one separate row never merged with a real user', () => {
  const p = build({
    events: [
      ev('giftsub', person('anna'), 5, 1),
      ev('giftsub', person('anna'), 20, 2),
      ev('giftsub', null, 10, 3),
      ev('giftsub', null, 5, 4),
      ev('giftsub', { id: 'real-anon', login: 'anoniem', name: 'Anoniem' }, 3, 5),
      ev('giftsub', person('wesleynederpel'), 99, 6),
    ],
  });
  assert.deepEqual(rowsOf(p, 'giftsubs'), [
    { rank: 1, name: 'Anna', detail: '25 Giftsubs' },
    { rank: 2, name: 'Anoniem', detail: '15 Giftsubs' },
    { rank: 3, name: 'Anoniem', detail: '3 Giftsubs' },
  ]);
});

test('bits: summed per user, anonymous cheers together under Anoniem', () => {
  const p = build({
    events: [
      ev('cheer', person('anna'), 2000, 1),
      ev('cheer', person('anna'), 3000, 2),
      ev('cheer', null, 100, 3),
      ev('cheer', null, 1, 4),
    ],
  });
  assert.deepEqual(rowsOf(p, 'bits'), [
    { rank: 1, name: 'Anna', detail: '5.000 Bits' },
    { rank: 2, name: 'Anoniem', detail: '101 Bits' },
  ]);
});

test('own channel never appears in any section', () => {
  const own = person('WesleyNederpel');
  const settings = { ...defaults(), sections: DEFAULT_SETTINGS.sections.map((s) => ({ ...s, enabled: true })) };
  const p = build({
    settings,
    chat: [chat('wesleynederpel', 50)],
    events: [ev('sub', own, 1, 1), ev('giftsub', own, 5, 2), ev('cheer', own, 5, 3), ev('donation', own, 500, 4)],
  });
  assert.deepEqual(p.sections.map((s) => s.key), ['opening', 'closing']);
});

test('donations disabled by default', () => {
  const p = build({ events: [ev('donation', person('anna'), 2500, 1)] });
  assert.ok(!p.sections.some((s) => s.key === 'donations'));
});

test('donations enabled: net of refunds, merged by name case-insensitively, anonymous separate, <= 0 dropped', () => {
  const settings = defaults();
  settings.sections = settings.sections.map((s) => (s.key === 'donations' ? { ...s, enabled: true } : s));
  const p = build({
    settings,
    events: [
      ev('donation', { id: 'd1', login: 'jan', name: 'Jan' }, 1000, 1),
      ev('donation', { id: 'd2', login: 'jan', name: 'JAN' }, 1500, 2),
      ev('donation', null, 700, 3),
      ev('donation', { id: 'd3', login: 'piet', name: 'Piet' }, 900, 4, { refundedCents: 900 }),
    ],
  });
  assert.deepEqual(rowsOf(p, 'donations'), [
    { rank: 1, name: 'JAN', detail: formatEuro(2500) },
    { rank: 2, name: 'Anoniem', detail: formatEuro(700) },
  ]);
});

test('selectSnapshotSession: open > recent closed (< 2h, not implicit, not test) > null', () => {
  const store = Store.open(':memory:');
  assert.equal(selectSnapshotSession(store, NOW), null);

  const implicit = store.openSession('implicit', at(0));
  store.closeSession(implicit, new Date(NOW.getTime() - 10 * 60_000));
  assert.equal(selectSnapshotSession(store, NOW), null, 'implicit sessions never appear');

  const old = store.openSession('stream_online', at(0));
  store.closeSession(old, new Date(NOW.getTime() - 3 * 3_600_000));
  assert.equal(selectSnapshotSession(store, NOW), null, 'older than 2h');

  const recent = store.openSession('stream_online', at(0));
  store.closeSession(recent, new Date(NOW.getTime() - 3_600_000));
  assert.equal(selectSnapshotSession(store, NOW)?.id, recent);

  const testId = store.openSession('test', at(0), true);
  store.closeSession(testId, new Date(NOW.getTime() - 60_000));
  assert.equal(selectSnapshotSession(store, NOW)?.id, recent, 'test sessions never');

  const open = store.openSession('stream_online', at(30));
  assert.equal(selectSnapshotSession(store, NOW)?.id, open);
});

test('no session: only opening and closing, sessionId null', () => {
  const p = build({ session: null });
  assert.equal(p.sessionId, null);
  assert.equal(p.isTest, false);
  assert.deepEqual(p.sections.map((s) => s.key), ['opening', 'closing']);
});

test('style comes from settings; isTest from session', () => {
  const settings = { ...defaults(), accent: '#123456', speedPxPerSec: 80, widthPct: 50 };
  const p = build({ settings, session: { ...session, isTest: true } });
  assert.deepEqual(p.style, {
    accent: '#123456',
    speedPxPerSec: 80,
    widthPct: 50,
    side: 'right',
    backdropOpacity: 0.78,
    sectionGapPx: 120,
  });
  assert.equal(p.isTest, true);
  assert.equal(p.sessionId, 7);
});

test('payload style carries side, backdropOpacity and sectionGapPx from the settings', () => {
  const settings = { ...defaults(), side: 'left' as const, backdropOpacity: 0.5, sectionGapPx: 200 };
  const p = build({ settings });
  assert.equal(p.style.side, 'left');
  assert.equal(p.style.backdropOpacity, 0.5);
  assert.equal(p.style.sectionGapPx, 200);
});

test('loadSettings: defaults, partial merge, per-section merge, copies', () => {
  const store = Store.open(':memory:');
  const d = loadSettings(store);
  assert.deepEqual(d, DEFAULT_SETTINGS);
  assert.notEqual(d, DEFAULT_SETTINGS);
  assert.notEqual(d.sections, DEFAULT_SETTINGS.sections);
  assert.notEqual(d.sections[0], DEFAULT_SETTINGS.sections[0]);
  d.sections[0]!.limit = 99;
  assert.equal(DEFAULT_SETTINGS.sections[0]!.limit, 5);

  store.putSetting('credits', {
    accent: '#000',
    sections: [
      { key: 'donations', enabled: true },
      { key: 'chatters', limit: 2 },
    ],
  });
  const s = loadSettings(store);
  assert.equal(s.accent, '#000');
  assert.equal(s.widthPct, 38);
  assert.deepEqual(s.sections.map((x) => x.key), ['donations', 'chatters', 'followers', 'subs', 'giftsubs', 'bits']);
  assert.deepEqual(s.sections[1], { key: 'chatters', enabled: true, limit: 2, title: 'ACTIEFSTE CHATTERS' });
  assert.deepEqual(s.sections[0], { key: 'donations', enabled: true, limit: 3, title: 'TOP 3 DONATEURS' });

  store.putSetting('credits', 'garbage');
  assert.deepEqual(loadSettings(store), DEFAULT_SETTINGS);
});

test('loadSettings: wrong types fall back per field, unknown keys ignored, __proto__ harmless', () => {
  const store = Store.open(':memory:');
  store.putSetting(
    'credits',
    JSON.parse(
      '{"__proto__":{"polluted":true},"evil":1,"accent":5,"speedPxPerSec":-1,"widthPct":"x","openingTitle":"Hi",' +
        '"extraExcluded":[1,"Bob",null],"sections":[{"key":"chatters","enabled":"false","limit":"x","title":7,"evil":1},' +
        '{"key":"nope","enabled":true},{"key":"bits","limit":0},{"key":"subs","limit":-2}]}',
    ),
  );
  const s = loadSettings(store);
  assert.equal(s.accent, '#F2711C');
  assert.equal(s.speedPxPerSec, 55);
  assert.equal(s.widthPct, 38);
  assert.equal(s.openingTitle, 'Hi');
  assert.deepEqual(s.extraExcluded, ['Bob']);
  assert.deepEqual(s.sections[0], DEFAULT_SETTINGS.sections[0]);
  assert.equal(s.sections[1]!.key, 'followers');
  assert.equal(s.sections[2]!.limit, 0);
  assert.equal(s.sections[3]!.limit, 5);
  assert.equal(s.sections.length, 6);
  assert.equal('evil' in s, false);
  assert.equal(({} as Record<string, unknown>).polluted, undefined);
  assert.equal(Object.hasOwn(s, 'polluted'), false);
  store.putSetting('credits', { extraExcluded: 'abc' });
  assert.deepEqual(loadSettings(store).extraExcluded, []);
  assert.doesNotThrow(() => buildCredits({ session: null, chat: [], events: [], settings: s, ownLogin: 'x', now: NOW }));
});

test('gifted subs stay out of Nieuwste Subs by default', () => {
  const p = build({ events: [ev('sub', person('anna'), 1, 1, { gifted: true }), ev('sub', person('bob'), 1, 2)] });
  assert.deepEqual(rowsOf(p, 'subs'), [{ name: 'Bob', detail: 'Nieuwe Sub' }]);
});

test('with includeGiftedInSubs they appear with detail "Giftsub ontvangen"', () => {
  const settings = { ...defaults(), includeGiftedInSubs: true };
  const p = build({ settings, events: [ev('sub', person('anna'), 1, 1, { gifted: true }), ev('sub', person('bob'), 1, 2)] });
  assert.deepEqual(rowsOf(p, 'subs'), [
    { name: 'Bob', detail: 'Nieuwe Sub' },
    { name: 'Anna', detail: 'Giftsub ontvangen' },
  ]);
});

test('a viewer with a gifted sub and a later own sub shows once, with the latest event', () => {
  const anna = person('anna');
  const settings = { ...defaults(), includeGiftedInSubs: true };
  const p = build({ settings, events: [ev('sub', anna, 1, 1, { gifted: true }), ev('resub', anna, 2, 5)] });
  assert.deepEqual(rowsOf(p, 'subs'), [{ name: 'Anna', detail: '2 maanden' }]);
});

function follower(login: string, min: number, name = login[0]!.toUpperCase() + login.slice(1)): Follower {
  return { userId: `id-${login}`, login, name, followedAt: at(min) };
}

test('followers section lists every follower, newest first, display name only', () => {
  const followers = Array.from({ length: 12 }, (_, i) => follower(`volger${i}`, i));
  const settings = defaults();
  assert.equal(settings.sections.find((s) => s.key === 'followers')?.limit, 0);
  const p = build({ followers, settings });
  const s = p.sections.find((x) => x.key === 'followers');
  assert.ok(s && 'rows' in s);
  assert.equal(s.title, 'NIEUWE VOLGERS');
  assert.equal(s.rows.length, 12);
  assert.equal(s.rows[0]!.name, 'Volger11');
  for (const r of s.rows) assert.deepEqual(r, { name: r.name, detail: '' });
  assert.ok(s.rows.every((r) => !('rank' in r)));
});

test('followers skips the broadcaster, default bots and extra excluded accounts (case-insensitive)', () => {
  const settings = { ...defaults(), extraExcluded: ['spammer'] };
  const p = build({
    followers: [follower('WesleyNederpel', 1), follower('nightbot', 2), follower('Spammer', 3), follower('echte', 4)],
    settings,
  });
  assert.deepEqual(rowsOf(p, 'followers'), [{ name: 'Echte', detail: '' }]);
});

test('followers section is left out when disabled or when the list is empty', () => {
  assert.equal(build({ followers: [] }).sections.some((s) => s.key === 'followers'), false);
  assert.equal(build().sections.some((s) => s.key === 'followers'), false);
  const settings = defaults();
  settings.sections = settings.sections.map((s) => (s.key === 'followers' ? { ...s, enabled: false } : s));
  assert.equal(build({ followers: [follower('a', 1)], settings }).sections.some((s) => s.key === 'followers'), false);
});

test('equal followedAt sorts by name', () => {
  const p = build({ followers: [follower('zed', 5), follower('anna', 5), follower('mo', 5)] });
  assert.deepEqual(rowsOf(p, 'followers').map((r) => r.name), ['Anna', 'Mo', 'Zed']);
});
