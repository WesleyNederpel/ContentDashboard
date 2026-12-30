import { cpSync, copyFileSync, mkdirSync, rmSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
// Optional first argument: output directory (the app build puts the web files in out/engines/live/web).
const out = process.argv[2] ? resolve(process.argv[2]) : join(root, 'dist', 'web');
// Found from here or from a parent node_modules (the app repo has one at its root).
const fontFiles = join(dirname(createRequire(import.meta.url).resolve('@fontsource/inter/package.json')), 'files');
const overlayOut = join(out, 'overlay');
const chatOut = join(out, 'chat');
const panelOut = join(out, 'panel');
const streamOut = join(out, 'stream');
const fontsOut = join(out, 'fonts');

rmSync(out, { recursive: true, force: true });
mkdirSync(overlayOut, { recursive: true });
mkdirSync(fontsOut, { recursive: true });
mkdirSync(chatOut, { recursive: true });
mkdirSync(panelOut, { recursive: true });
mkdirSync(streamOut, { recursive: true });

await build({
  entryPoints: [join(root, 'web', 'overlay', 'main.ts')],
  outfile: join(overlayOut, 'main.js'),
  bundle: true,
  format: 'esm',
  target: 'chrome120',
  minify: true,
  logLevel: 'warning',
});

await build({
  entryPoints: [join(root, 'web', 'chat', 'main.ts')],
  outfile: join(chatOut, 'main.js'),
  bundle: true,
  format: 'esm',
  target: 'chrome120',
  minify: true,
  logLevel: 'warning',
});

await build({
  entryPoints: [join(root, 'web', 'panel', 'main.ts')],
  outfile: join(panelOut, 'main.js'),
  bundle: true,
  format: 'esm',
  target: 'chrome120',
  minify: true,
  logLevel: 'warning',
});

await build({
  entryPoints: [join(root, 'web', 'stream', 'main.ts')],
  outfile: join(streamOut, 'main.js'),
  bundle: true,
  format: 'esm',
  target: 'chrome120',
  minify: true,
  logLevel: 'warning',
});

for (const f of ['index.html', 'stream.css']) copyFileSync(join(root, 'web', 'stream', f), join(streamOut, f));
for (const d of ['fonts', 'img']) cpSync(join(root, 'web', 'stream', d), join(streamOut, d), { recursive: true });
for (const f of ['index.html', 'panel.css']) copyFileSync(join(root, 'web', 'panel', f), join(panelOut, f));
for (const f of ['index.html', 'chat.css']) copyFileSync(join(root, 'web', 'chat', f), join(chatOut, f));
cpSync(join(root, 'web', 'chat', 'icons'), join(chatOut, 'icons'), { recursive: true });

for (const f of ['index.html', 'overlay.css']) copyFileSync(join(root, 'web', 'overlay', f), join(overlayOut, f));
for (const w of [400, 500, 600]) {
  const name = `inter-latin-${w}-normal.woff2`;
  copyFileSync(join(fontFiles, name), join(fontsOut, name));
}
console.log(`Built overlay, chat, stream and panel to ${out}`);
