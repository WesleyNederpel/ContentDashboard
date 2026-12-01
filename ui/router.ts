import { el } from './dom.ts';

export type ScreenId = 'home' | 'live' | 'review' | 'activity' | 'videos' | 'stats' | 'library' | 'settings';
export type ScreenHandle = { show(): void; hide(): void };
export type ScreenDef = { id: ScreenId; title: string; mount(root: HTMLElement): ScreenHandle };

/** One sidebar button and one content section per screen; only the shown screen is active (and may poll). */
export function createRouter(sidebar: HTMLElement, content: HTMLElement, screens: ScreenDef[]): { show(id: ScreenId): void } {
  const entries = new Map<ScreenId, { button: HTMLButtonElement; root: HTMLElement; handle: ScreenHandle }>();
  let current: ScreenId | null = null;

  function show(id: ScreenId): void {
    if (id === current || !entries.has(id)) return;
    if (current) entries.get(current)!.handle.hide();
    for (const [key, e] of entries) {
      e.button.classList.toggle('active', key === id);
      e.button.setAttribute('aria-current', key === id ? 'page' : 'false');
      e.root.hidden = key !== id;
    }
    current = id;
    entries.get(id)!.handle.show();
  }

  for (const s of screens) {
    const button = el('button', undefined, s.title);
    button.type = 'button';
    button.addEventListener('click', () => show(s.id));
    sidebar.append(button);
    const root = el('section', 'panel');
    root.hidden = true;
    content.append(root);
    entries.set(s.id, { button, root, handle: s.mount(root) });
  }
  if (screens[0]) show(screens[0].id);
  return { show };
}
