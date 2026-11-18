import { test } from 'node:test';
import assert from 'node:assert/strict';
import { parseParams } from '../../web/chat/params.ts';

test('defaults when no params', () => {
  assert.deepEqual(parseParams(''), { size: 30, bg: 0 });
});

test('reads size and bg', () => {
  assert.deepEqual(parseParams('?size=44&bg=0.6'), { size: 44, bg: 0.6 });
});

test('clamps size to 10-120 and bg to 0-1', () => {
  assert.deepEqual(parseParams('?size=5&bg=-1'), { size: 10, bg: 0 });
  assert.deepEqual(parseParams('?size=999&bg=7'), { size: 120, bg: 1 });
});

test('size is an integer', () => {
  assert.equal(parseParams('?size=30.7').size, 31);
});

test('garbage falls back to defaults', () => {
  assert.deepEqual(parseParams('?size=abc&bg=xyz'), { size: 30, bg: 0 });
  assert.deepEqual(parseParams('?size=&bg='), { size: 30, bg: 0 });
  assert.deepEqual(parseParams('?size=Infinity&bg=NaN'), { size: 30, bg: 0 });
});
