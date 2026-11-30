import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  formatCount,
  formatEuro,
  chatDetail,
  resubDetail,
  giftsubDetail,
  bitsDetail,
} from '../../src/shared/format.ts';

test('formatCount uses nl-NL thousands separator', () => {
  assert.equal(formatCount(5000), '5.000');
});

test('formatEuro uses nl-NL comma and a non-breaking space before the euro sign', () => {
  assert.equal(formatEuro(2500), '€ 25,00');
});

test('chatDetail pluralises messages', () => {
  assert.equal(chatDetail(1), '1 bericht');
  assert.equal(chatDetail(245), '245 berichten');
});

test('resubDetail pluralises months', () => {
  assert.equal(resubDetail(1), '1 maand');
  assert.equal(resubDetail(12), '12 maanden');
});

test('giftsubDetail pluralises giftsubs', () => {
  assert.equal(giftsubDetail(1), '1 Giftsub');
  assert.equal(giftsubDetail(25), '25 Giftsubs');
});

test('bitsDetail pluralises bits', () => {
  assert.equal(bitsDetail(1), '1 Bit');
  assert.equal(bitsDetail(5000), '5.000 Bits');
});
