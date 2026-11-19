import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const css = readFileSync(new URL('../../web/panel/panel.css', import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');

test('hint links use the panel accent colour, not the browser default blue/purple', () => {
  const m = css.match(/(^|\})\s*\.hint a(?::link)?\s*(,[^{]*)?\{([^}]*)\}/);
  assert.ok(m, 'rule for .hint a exists');
  assert.match(m[3], /(^|;|\s)color:\s*var\(--accent\)/);
  assert.match(css, /--accent:/);
});
