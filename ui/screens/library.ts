import { clip, EngineError } from '../api.ts';
import { button, el } from '../dom.ts';
import type { EngineStatusLike } from '../engine-labels.ts';
import type { ScreenDef } from '../router.ts';
import { streamApp } from '../streamapp.ts';
import { reviewEngineMessage } from './review-model.ts';
import { LIBRARY_LIMIT, libraryRows, type LibraryRow } from './library-model.ts';

/** Library: the sound effects and overlays, searchable, with one player at a time. */
export const libraryScreen: ScreenDef = {
  id: 'library',
  title: 'Library',
  mount(root) {
    root.append(el('h1', undefined, 'Library'));
    const message = el('p', 'videos-message');
    message.hidden = true;
    const main = el('div', 'videos-screen');
    root.append(message, main);

    const filter = Object.assign(el('input'), { type: 'search', placeholder: 'Search name, folder or tag' });
    filter.setAttribute('aria-label', 'Search the library');
    const count = el('span', 'muted small-text');
    const bar = el('div', 'toolbar');
    bar.append(filter, count);
    const player = el('div', 'library-player');
    player.hidden = true;
    const table = el('table', 'table');
    main.append(bar, player, table);

    let data: unknown = null;
    let engines: EngineStatusLike[] = [];
    let enginesKnown = false;
    let pollError: string | null = null;
    let shown = false;
    let seq = 0;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let tries = 0;

    const stop = (): void => {
      for (const m of player.querySelectorAll('audio, video')) (m as HTMLMediaElement).pause();
      player.replaceChildren(); // dropping the element ends the sound and the download
      player.hidden = true;
    };

    function play(r: LibraryRow): void {
      stop();
      const close = button('Close', stop);
      const media = r.media === 'audio' ? el('audio') : r.media === 'image' ? el('img') : el('video');
      if (media instanceof HTMLMediaElement) {
        media.controls = true;
        media.autoplay = true;
      } else {
        (media as HTMLImageElement).alt = r.name;
      }
      media.addEventListener('error', () => {
        if (!media.isConnected) return;
        media.remove();
        player.insertBefore(el('p', 'errors', `Could not play ${r.name}.`), close);
      });
      media.setAttribute('src', r.url);
      player.append(el('strong', undefined, r.name), media, close);
      player.hidden = false;
    }

    function render(): void {
      const msg = (enginesKnown ? reviewEngineMessage(engines) : null) ?? pollError;
      message.hidden = !msg;
      message.textContent = msg ?? '';
      main.hidden = !!msg;
      if (msg) {
        stop();
        return;
      }
      const all = libraryRows(data, '');
      const rows = libraryRows(data, filter.value);
      count.textContent = `${rows.length} of ${all.length} files`;
      const header = el('tr');
      header.append(el('th', undefined, 'Name'), el('th', undefined, 'Folder'), el('th', 'num', 'Size'), el('th'));
      const body = rows.slice(0, LIBRARY_LIMIT).map((r) => {
        const tr = el('tr');
        const name = el('td', undefined, r.name);
        name.append(el('div', 'muted small-text', r.path));
        const play_ = button('▶', () => play(r));
        play_.classList.add('small');
        play_.setAttribute('aria-label', `Play ${r.name}`);
        const act = el('td');
        act.append(play_);
        tr.append(name, el('td', undefined, r.kind), el('td', 'num', r.sizeLabel), act);
        return tr;
      });
      const more = el('tr');
      const moreCell = el('td', 'muted', `Showing ${LIBRARY_LIMIT}: search to narrow down.`);
      moreCell.colSpan = 4;
      more.append(moreCell);
      table.replaceChildren(header, ...body, ...(rows.length > LIBRARY_LIMIT ? [more] : []));
    }

    async function load(): Promise<void> {
      clearTimeout(retry);
      if (!shown || data != null) return render();
      const mine = ++seq;
      try {
        const d = await clip.get<unknown>('/api/library');
        if (mine !== seq) return;
        data = d;
        tries = 0;
        pollError = null;
      } catch (e) {
        if (mine !== seq) return;
        pollError = e instanceof EngineError && e.status === 0 ? 'The clip engine is not running.' : e instanceof Error ? e.message : String(e);
      }
      render();
      if (data == null && shown && tries++ < 5) retry = setTimeout(() => void load(), 5000); // bounded retry
    }

    filter.addEventListener('input', render);

    const onEngines = (list: EngineStatusLike[]): void => {
      engines = list;
      enginesKnown = true;
      pollError = null;
      render();
      if (shown) void load(); // the engine came back: try again if nothing is loaded yet
    };
    if (streamApp) {
      void streamApp.enginesStatus().then(onEngines).catch(() => {});
      streamApp.onEnginesStatus(onEngines);
    }

    return {
      show() {
        shown = true;
        tries = 0;
        render();
        void load();
      },
      hide() {
        shown = false;
        clearTimeout(retry);
        seq++;
        stop(); // leaving the screen stops the sound
      },
    };
  },
};
