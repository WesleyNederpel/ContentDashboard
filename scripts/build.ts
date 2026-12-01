import { execFileSync } from 'node:child_process';
import { copyFileSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';
import { scopePanelCss } from './scope-panel-css.ts';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(root, 'out');

rmSync(out, { recursive: true, force: true });
mkdirSync(join(out, 'shell'), { recursive: true });
mkdirSync(join(out, 'ui'), { recursive: true });
mkdirSync(join(out, 'assets'), { recursive: true });

await build({
  entryPoints: [join(root, 'shell', 'main.ts')],
  outfile: join(out, 'shell', 'main.js'),
  bundle: true,
  platform: 'node',
  format: 'esm',
  target: 'node24',
  external: ['electron', 'electron-updater'],
  logLevel: 'warning',
});

await build({
  entryPoints: [join(root, 'shell', 'preload.ts')],
  outfile: join(out, 'shell', 'preload.cjs'),
  bundle: true,
  platform: 'node',
  format: 'cjs',
  target: 'node24',
  external: ['electron'],
  logLevel: 'warning',
});

await build({
  entryPoints: [join(root, 'ui', 'main.ts')],
  outfile: join(out, 'ui', 'main.js'),
  bundle: true,
  format: 'iife',
  target: 'chrome140',
  logLevel: 'warning',
});

// Live engine: one ESM bundle (ws included) run by the app's own runtime as plain Node (shell/live-engine.ts).
// The banner gives bundled CommonJS code (ws) a working require() for Node built-ins.
const liveOut = join(out, 'engines', 'live');
mkdirSync(liveOut, { recursive: true });
await build({
  entryPoints: [join(root, 'engines', 'live', 'src', 'main.ts')],
  outfile: join(liveOut, 'main.mjs'),
  bundle: true,
  platform: 'node',
  format: 'esm',
  target: 'node24',
  // ws loads these two native add-ons optionally; they are not installed.
  external: ['bufferutil', 'utf-8-validate'],
  banner: { js: "import { createRequire as __createRequire } from 'node:module'; const require = __createRequire(import.meta.url);" },
  logLevel: 'warning',
});
execFileSync(process.execPath, [join(root, 'engines', 'live', 'scripts', 'build-web.ts'), join(liveOut, 'web')], { stdio: 'inherit' });

copyFileSync(join(root, 'ui', 'index.html'), join(out, 'ui', 'index.html'));
copyFileSync(join(root, 'ui', 'style.css'), join(out, 'ui', 'style.css'));
// Chart.js (vendored in the clip engine, no new dependency) is a plain script the screens use as a global (ui/charts.ts).
mkdirSync(join(out, 'ui', 'vendor'), { recursive: true });
copyFileSync(join(root, 'engines', 'clip', 'dashboard', 'vendor', 'chart.umd.min.js'), join(out, 'ui', 'vendor', 'chart.umd.min.js'));
// The Live screen reuses the live panel's modules, so it needs the panel's styles, scoped under .live-screen.
writeFileSync(join(out, 'ui', 'live-panel.css'), scopePanelCss(readFileSync(join(root, 'engines', 'live', 'web', 'panel', 'panel.css'), 'utf8')));
copyFileSync(join(root, 'assets', 'icon.ico'), join(out, 'assets', 'icon.ico'));
