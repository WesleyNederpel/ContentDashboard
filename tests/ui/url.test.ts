import { test } from 'node:test';
import assert from 'node:assert/strict';
import { safeUrl } from '../../ui/url.ts';

test('safeUrl keeps http(s) links only', () => {
  assert.equal(safeUrl('https://example.com/a?b=1'), 'https://example.com/a?b=1');
  assert.equal(safeUrl('HTTP://example.com'), 'HTTP://example.com');
  for (const bad of ['JaVaScRiPt:alert(1)', ' javascript:alert(1)', 'javascript:alert(1)', 'data:text/html,x', 'vbscript:x', 'file:///x', '//example.com', 'ftp://x', '', null, undefined, 5, {}])
    assert.equal(safeUrl(bad), '', String(bad));
});
