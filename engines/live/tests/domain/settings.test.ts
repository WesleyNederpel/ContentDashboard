import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Store } from '../../src/db/store.ts';
import {
  DEFAULT_SETTINGS,
  SECTION_LABELS,
  loadSettings,
  validateSettings,
  type CreditsSettings,
} from '../../src/domain/settings.ts';

const clone = (): CreditsSettings => structuredClone(DEFAULT_SETTINGS);

function errorsOf(input: unknown): string[] {
  const r = validateSettings(input);
  assert.equal(r.ok, false);
  return r.ok ? [] : r.errors;
}

test('defaults include the new style fields', () => {
  assert.equal(DEFAULT_SETTINGS.side, 'right');
  assert.equal(DEFAULT_SETTINGS.backdropOpacity, 0.78);
  assert.equal(DEFAULT_SETTINGS.sectionGapPx, 120);
  assert.equal(DEFAULT_SETTINGS.includeGiftedInSubs, false);
});

test('loadSettings keeps the stored section order and appends missing keys', () => {
  const store = Store.open(':memory:');
  store.putSetting('credits', {
    sections: [
      { key: 'bits', enabled: true, limit: 4, title: 'B' },
      { key: 'chatters', enabled: false, limit: 2, title: 'C' },
    ],
  });
  const s = loadSettings(store);
  assert.deepEqual(s.sections.map((x) => x.key), ['bits', 'chatters', 'followers', 'subs', 'giftsubs', 'donations']);
  assert.equal(s.sections[0]!.limit, 4);
  assert.equal(s.sections[1]!.enabled, false);
});

test('loadSettings of a Fase 3 value (no new fields) fills the new fields with defaults', () => {
  const store = Store.open(':memory:');
  store.putSetting('credits', { accent: '#112233', speedPxPerSec: 60, widthPct: 40, extraExcluded: ['x'] });
  const s = loadSettings(store);
  assert.equal(s.accent, '#112233');
  assert.equal(s.side, 'right');
  assert.equal(s.backdropOpacity, 0.78);
  assert.equal(s.sectionGapPx, 120);
  assert.equal(s.includeGiftedInSubs, false);
});

test('validateSettings accepts DEFAULT_SETTINGS unchanged', () => {
  const r = validateSettings(clone());
  assert.equal(r.ok, true);
  if (r.ok) assert.deepEqual(r.settings, DEFAULT_SETTINGS);
});

test('validateSettings reports each out-of-range field in Dutch', () => {
  const s = clone();
  s.speedPxPerSec = 5;
  s.widthPct = 70;
  s.accent = 'red';
  s.sectionGapPx = 10;
  s.sections[0]!.limit = 0;
  s.sections[1]!.title = '   ';
  const errors = errorsOf(s);
  assert.equal(errors.length, 6);
  for (const e of errors) {
    assert.equal(typeof e, 'string');
    assert.ok(e.length > 0);
    assert.ok(!e.includes('\u2014') && !e.includes('\u2013'), e);
  }
});

test('validateSettings rejects a section list with a missing or duplicated key', () => {
  const missing = clone();
  missing.sections.pop();
  assert.ok(errorsOf(missing).length >= 1);
  const dup = clone();
  dup.sections[1] = { ...dup.sections[0]! };
  assert.ok(errorsOf(dup).length >= 1);
});

test('validateSettings rejects non-objects and bad side, opacity, gifted, subtitle length', () => {
  assert.ok(errorsOf(null).length >= 1);
  const s = clone() as unknown as Record<string, unknown>;
  s.side = 'middle';
  s.backdropOpacity = 1.5;
  s.includeGiftedInSubs = 'yes';
  s.openingSubtitle = 'x'.repeat(81);
  assert.equal(errorsOf(s).length, 4);
});

test('exclusion list is normalized: @NightBot, "  Foo ", foo, "" -> nightbot, foo', () => {
  const s = clone();
  s.extraExcluded = ['@NightBot', '  Foo ', 'foo', ''];
  const r = validateSettings(s);
  assert.equal(r.ok, true);
  if (r.ok) assert.deepEqual(r.settings.extraExcluded, ['nightbot', 'foo']);
});

test('an invalid login like "a b" is an error, not stored', () => {
  const s = clone();
  s.extraExcluded = ['a b'];
  const errors = errorsOf(s);
  assert.equal(errors.length, 1);
  assert.ok(errors[0]!.startsWith('Extra uitgesloten accounts'));
});

test('exclusion list is capped at 100 entries', () => {
  const s = clone();
  s.extraExcluded = Array.from({ length: 101 }, (_, i) => `user${i}`);
  assert.equal(errorsOf(s).length, 1);
});

test('defaults put followers after chatters and before subs', () => {
  assert.deepEqual(DEFAULT_SETTINGS.sections.map((s) => s.key), ['chatters', 'followers', 'subs', 'giftsubs', 'bits', 'donations']);
  const f = DEFAULT_SETTINGS.sections[1]!;
  assert.deepEqual(f, { key: 'followers', enabled: true, limit: 0, title: 'NIEUWE VOLGERS' });
  assert.equal(SECTION_LABELS.followers, 'Nieuwe volgers');
});

test('loadSettings inserts a missing followers section right after chatters', () => {
  const store = Store.open(':memory:');
  const sec = (key: string) => ({ key, enabled: true, limit: 3, title: key });
  store.putSetting('credits', { sections: ['subs', 'chatters', 'giftsubs', 'bits', 'donations'].map(sec) });
  const s = loadSettings(store);
  assert.deepEqual(s.sections.map((x) => x.key), ['subs', 'chatters', 'followers', 'giftsubs', 'bits', 'donations']);
  assert.equal(s.sections[2]!.title, 'NIEUWE VOLGERS');
});

test('loadSettings puts followers first when the stored sections have no chatters either', () => {
  const store = Store.open(':memory:');
  const sec = (key: string) => ({ key, enabled: true, limit: 3, title: key });
  store.putSetting('credits', { sections: ['bits', 'subs'].map(sec) });
  const s = loadSettings(store);
  assert.deepEqual(s.sections.map((x) => x.key), ['followers', 'bits', 'subs', 'chatters', 'giftsubs', 'donations']);
});

test('validateSettings accepts any limit for followers and keeps the default', () => {
  for (const limit of [0, 99, undefined]) {
    const s = clone();
    (s.sections[1] as unknown as Record<string, unknown>).limit = limit;
    const r = validateSettings(s);
    assert.equal(r.ok, true);
    if (r.ok) assert.equal(r.settings.sections[1]!.limit, 0);
  }
});

test('validateSettings accepts a list missing only followers and inserts it after chatters', () => {
  const s = clone();
  s.sections = s.sections.filter((x) => x.key !== 'followers');
  const r = validateSettings(s);
  assert.equal(r.ok, true);
  if (r.ok) {
    assert.equal(r.settings.sections[1]!.key, 'followers');
    assert.equal(r.settings.sections[1]!.enabled, true);
    assert.equal(r.settings.sections[1]!.title, 'NIEUWE VOLGERS');
    assert.equal(r.settings.sections.length, 6);
  }
});

test('validateSettings still rejects a duplicate or a missing non-followers section', () => {
  const msg = 'Secties moet elk van de 6 onderdelen precies een keer bevatten.';
  const missing = clone();
  missing.sections = missing.sections.filter((x) => x.key !== 'subs');
  assert.ok(errorsOf(missing).includes(msg));
  const dup = clone();
  dup.sections[2] = { ...dup.sections[0]! };
  assert.ok(errorsOf(dup).includes(msg));
});
