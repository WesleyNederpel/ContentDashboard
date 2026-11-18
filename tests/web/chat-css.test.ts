import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

// OBS Browser Sources inject a default custom CSS after the page's own CSS:
//   body { background-color: rgba(0, 0, 0, 0); margin: 0px auto; overflow: hidden; }
// That rule wins over any background set on `body`, so the `bg` URL param must
// colour an element OBS does not touch.
const css = readFileSync(new URL('../../web/chat/chat.css', import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');

function rule(selector: string): string {
  // Match a rule whose selector list is exactly `selector` (not `html, body`).
  const re = new RegExp(`(^|\\})\\s*${selector.replace(/[#.]/g, '\\$&')}\\s*\\{([^}]*)\\}`);
  const m = css.match(re);
  assert.ok(m, `rule for ${selector} exists`);
  return m[2];
}

test('the bg background is not on body (OBS default CSS overrides it)', () => {
  assert.doesNotMatch(rule('body'), /background/);
});

test('the bg background is on #chat', () => {
  assert.match(rule('#chat'), /background:\s*rgba\(0,\s*0,\s*0,\s*var\(--bg\)\)/);
});
