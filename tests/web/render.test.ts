import { test } from 'node:test';
import assert from 'node:assert/strict';
import { safeAccent, safeWidthPct } from '../../web/overlay/render.ts';

test('safeAccent accepts hex colours only', () => {
  assert.equal(safeAccent('#abc'), '#abc');
  assert.equal(safeAccent('#F2711C'), '#F2711C');
  assert.equal(safeAccent('red; background:url(x)'), '#F2711C');
  assert.equal(safeAccent(undefined), '#F2711C');
});

test('safeWidthPct falls back to 38 outside 10..100', () => {
  assert.equal(safeWidthPct(50), 50);
  assert.equal(safeWidthPct(5), 38);
  assert.equal(safeWidthPct(Number.NaN), 38);
  assert.equal(safeWidthPct('50'), 38);
});
