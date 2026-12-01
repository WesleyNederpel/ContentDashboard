import { safeUrl } from './url.ts';

export function el<K extends keyof HTMLElementTagNameMap>(tag: K, className?: string, text?: string): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/** Pause every <audio>/<video> under `root` (a screen that is hidden must not play on). */
export function pauseMedia(root: ParentNode): void {
  for (const m of root.querySelectorAll('audio, video')) (m as HTMLMediaElement).pause();
}

export function button(label: string, onClick: () => void): HTMLButtonElement {
  const b = el('button', undefined, label);
  b.type = 'button';
  b.addEventListener('click', onClick);
  return b;
}

/** A link that opens in the system browser (the shell hands http(s) pages over); without a safe http(s) href it is plain text. */
export function externalLink(text: string, href: unknown, className?: string): HTMLAnchorElement | Text {
  const url = safeUrl(href);
  if (!url) return document.createTextNode(text);
  const a = el('a', className, text);
  a.href = url;
  a.target = '_blank';
  a.rel = 'noopener noreferrer';
  return a;
}
