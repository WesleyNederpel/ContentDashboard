import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync, rmSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');

test('build produces the shell and the UI without .ts imports', () => {
  rmSync(join(root, 'out'), { recursive: true, force: true });
  execFileSync(process.execPath, [join(root, 'scripts', 'build.ts')], { cwd: root, stdio: 'pipe' });

  const main = join(root, 'out', 'shell', 'main.js');
  assert.ok(existsSync(main), 'out/shell/main.js exists');
  assert.ok(existsSync(join(root, 'out', 'ui', 'index.html')), 'out/ui/index.html exists');
  assert.ok(existsSync(join(root, 'out', 'ui', 'main.js')), 'out/ui/main.js exists');
  assert.ok(existsSync(join(root, 'out', 'ui', 'style.css')), 'out/ui/style.css exists');

  assert.ok(existsSync(join(root, 'out', 'ui', 'vendor', 'chart.umd.min.js')), 'the vendored Chart.js is copied');
  assert.match(readFileSync(join(root, 'out', 'ui', 'index.html'), 'utf8'), /vendor\/chart\.umd\.min\.js[^]*main\.js/, 'Chart.js loads before main.js');

  const live = join(root, 'out', 'engines', 'live');
  assert.ok(existsSync(join(live, 'main.mjs')), 'out/engines/live/main.mjs exists');
  assert.ok(existsSync(join(live, 'web', 'panel', 'index.html')), 'live web panel is built');
  assert.ok(existsSync(join(live, 'web', 'fonts')), 'live web fonts are built');
  const liveCode = readFileSync(join(live, 'main.mjs'), 'utf8');
  assert.doesNotMatch(liveCode, /(?:from\s*|import\s*\(?\s*|require\s*\(\s*)["'][^"']*\.ts["']/, 'no .ts imports in the live bundle');

  const code = readFileSync(main, 'utf8');
  assert.doesNotMatch(code, /(?:from\s*|import\s*\(?\s*|require\s*\(\s*)["'][^"']*\.ts["']/, 'no .ts imports');
});
