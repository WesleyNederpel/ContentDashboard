import { copyFileSync, mkdirSync, rmSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';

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

copyFileSync(join(root, 'ui', 'index.html'), join(out, 'ui', 'index.html'));
copyFileSync(join(root, 'ui', 'style.css'), join(out, 'ui', 'style.css'));
copyFileSync(join(root, 'assets', 'icon.ico'), join(out, 'assets', 'icon.ico'));
