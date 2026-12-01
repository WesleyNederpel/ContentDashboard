import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { scopePanelCss } from '../../scripts/scope-panel-css.ts';

test('page-level rules are dropped and the colours move onto .live-screen', () => {
  const out = scopePanelCss(
    "@font-face { font-family: 'Inter'; src: url('/fonts/x.woff2'); }\n:root { --accent: #F2711C; --bg: #0f0f11; }\n* { box-sizing: border-box; }\nbody { margin: 0; background: var(--bg); }\n.row { display: flex; }\n#view > .field { margin-top: 1rem; }\n",
  );
  assert.ok(out.startsWith('.live-screen {'));
  assert.match(out, /--accent: #F2711C/);
  assert.doesNotMatch(out, /@font-face|box-sizing|body\s*\{|:root/);
  assert.match(out, /\.row \{ display: flex; \}/);
  assert.match(out, /\.live-view > \.field/);
});

test("the real panel.css keeps its rules inside one .live-screen block with balanced braces", () => {
  const out = scopePanelCss(readFileSync(new URL('../../engines/live/web/panel/panel.css', import.meta.url), 'utf8'));
  assert.equal(out.split('{').length, out.split('}').length);
  assert.match(out, /\.section-row \{/);
  assert.match(out, /@media \(max-width: 40rem\)/);
  assert.doesNotMatch(out, /@font-face|^\s*body\s*\{/m);
});
