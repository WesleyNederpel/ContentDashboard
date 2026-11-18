import { test } from 'node:test';
import assert from 'node:assert/strict';
import { scrollOffset, scrollDurationMs } from '../../web/overlay/scroll.ts';

test('scrollOffset is time-based', () => {
  assert.equal(scrollOffset(2000, 55, 1080), 970);
  assert.equal(scrollOffset(0, 55, 1080), 1080);
  assert.equal(scrollDurationMs(2000, 1080, 55), Math.ceil(((2000 + 1080) / 55) * 1000));
});
