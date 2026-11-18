import { cpSync, copyFileSync, mkdirSync, rmSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(root, 'dist', 'web');
const overlayOut = join(out, 'overlay');
const chatOut = join(out, 'chat');
const fontsOut = join(out, 'fonts');

rmSync(out, { recursive: true, force: true });
mkdirSync(overlayOut, { recursive: true });
mkdirSync(fontsOut, { recursive: true });
mkdirSync(chatOut, { recursive: true });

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

for (const f of ['index.html', 'chat.css']) copyFileSync(join(root, 'web', 'chat', f), join(chatOut, f));
cpSync(join(root, 'web', 'chat', 'icons'), join(chatOut, 'icons'), { recursive: true });

for (const f of ['index.html', 'overlay.css']) copyFileSync(join(root, 'web', 'overlay', f), join(overlayOut, f));
for (const w of [400, 500, 600]) {
  const name = `inter-latin-${w}-normal.woff2`;
  copyFileSync(join(root, 'node_modules', '@fontsource', 'inter', 'files', name), join(fontsOut, name));
}
console.log(`Built overlay and chat to ${out}`);
