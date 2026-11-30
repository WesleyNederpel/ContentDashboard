import { test } from 'node:test';
import assert from 'node:assert/strict';
import { sep } from 'node:path';
import { loadConfig } from '../src/config.ts';

test('webRoot comes from STREAM_CREDITS_WEB_ROOT when set', () => {
  assert.equal(loadConfig({ APPDATA: 'x', STREAM_CREDITS_WEB_ROOT: 'y' }).webRoot, 'y');
});

test('webRoot defaults to dist/web next to the sources', () => {
  assert.match(loadConfig({ APPDATA: 'x' }).webRoot.split(sep).join('/'), /\/dist\/web$/);
});
