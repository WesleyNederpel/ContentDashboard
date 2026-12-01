import { test } from 'node:test';
import assert from 'node:assert/strict';
import { libraryRows, mediaKind } from '../../ui/screens/library-model.ts';

const data = [
  { kind: 'sfx', path: 'impact/Boom Big.wav', name: 'Boom Big', ext: '.wav', size: 2048 },
  { kind: 'sfx', path: 'misc/pop.mp3', name: 'pop', ext: '.mp3', size: 512, tags: ['boom', 'cartoon'] },
  { kind: 'overlays', path: 'fx/spark.mp4', name: 'spark', ext: '.mp4', size: 4096, description: 'A BOOMING flash' },
  { kind: 'overlays', path: 'fx/logo.png', name: 'logo', ext: '.png', size: 100 },
];

test('filter matches name, tag and description, case-insensitively', () => {
  assert.deepEqual(libraryRows(data, 'boom').map((r) => r.name), ['Boom Big', 'pop', 'spark']);
  assert.deepEqual(libraryRows(data, 'BOOM BIG').map((r) => r.name), ['Boom Big']);
});

test('an empty filter returns all rows; junk data is skipped', () => {
  assert.equal(libraryRows(data, '').length, 4);
  assert.equal(libraryRows(data, '  ').length, 4);
  assert.deepEqual(libraryRows(null, ''), []);
  assert.deepEqual(libraryRows([{ nope: 1 }, 5], ''), []);
});

test('a path with spaces and odd characters gives an encoded media URL', () => {
  const [r] = libraryRows(data, 'boom big');
  assert.ok(r!.url.endsWith('/media/sfx/impact/Boom%20Big.wav'));
  const odd = libraryRows([{ kind: 'sfx', path: 'a b/<x>"#.mp3', name: 'x', ext: '.mp3', size: 1 }], '')[0]!;
  assert.ok(odd.url.endsWith('/media/sfx/a%20b/%3Cx%3E%22%23.mp3'));
});

test('media kind follows the extension; size is in KB', () => {
  assert.equal(mediaKind('.WAV'), 'audio');
  assert.equal(mediaKind('.png'), 'image');
  assert.equal(mediaKind('.mp4'), 'video');
  assert.equal(libraryRows(data, 'logo')[0]!.sizeLabel, '0 KB');
  assert.equal(libraryRows(data, 'spark')[0]!.sizeLabel, '4 KB');
});

test('a path without a dot gets an empty extension', () => {
  const r = libraryRows([{ kind: 'sfx', path: 'misc/readme', name: 'readme', size: 1 }], '')[0]!;
  assert.equal(r.ext, '');
});

test('the extension comes from the file name, not a dotted folder', () => {
  const r = libraryRows([{ kind: 'overlays', path: 'v1.2/readme', name: 'readme', size: 1 }], '')[0]!;
  assert.equal(r.ext, '');
});
