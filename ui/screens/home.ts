import { clip, live } from '../api.ts';
import { el } from '../dom.ts';
import type { EngineStatusLike } from '../engine-labels.ts';
import type { ScreenDef, ScreenId } from '../router.ts';
import { streamApp } from '../streamapp.ts';
import { homeBoard, type HomeCard, type HomeInput } from './home-model.ts';
import { clipsRole, setupSummary } from './setup-model.ts';

const POLL_MS = 10_000;

/** Home: the status board (live, engines, Claude, Discord, review, posts, setup). */
export function createHomeScreen(goTo: (id: ScreenId) => void): ScreenDef {
  return {
    id: 'home',
    title: 'Home',
    mount(root) {
      root.append(el('h1', undefined, 'Home'));
      const cards = el('div', 'cards');
      root.append(cards);

      let engines: EngineStatusLike[] = [];
      let answers: Omit<HomeInput, 'engines'> = { live: null, claude: null, discord: null, review: null, posting: null };
      let setupLine: string | null = null;
      let setupSeq = 0;
      let timer: ReturnType<typeof setInterval> | undefined;
      let seq = 0;

      const render = (): void => {
        cards.replaceChildren();
        for (const c of homeBoard({ engines, ...answers, setupSummary: setupLine })) cards.append(cardNode(c, goTo));
      };

      const poll = async (): Promise<void> => {
        const mine = ++seq;
        const up = (name: string): boolean => engines.find((e) => e.name === name)?.state === 'running';
        const ask = <T>(run: boolean, call: () => Promise<T>): Promise<T | null> => (run ? call().catch(() => null) : Promise.resolve(null));
        const [liveStatus, claude, discord, review, posting] = await Promise.all([
          ask(up('live'), () => live.get<HomeInput['live'] & object>('/api/status')),
          ask(up('clip'), () => clip.get<HomeInput['claude'] & object>('/api/claude')),
          ask(up('clip'), () => clip.get<HomeInput['discord'] & object>('/api/discord')),
          ask(up('clip'), () => clip.get<NonNullable<HomeInput['review']>>('/api/review')),
          ask(up('clip'), () => clip.get<HomeInput['posting'] & object>('/api/posting/day')),
        ]);
        if (mine !== seq) return; // a newer poll started meanwhile
        answers = { live: liveStatus, claude, discord, review: Array.isArray(review) ? review : null, posting };
        render();
      };

      // The setup check runs the probes, so it is asked on show, not on every poll.
      const checkSetup = async (): Promise<void> => {
        if (!streamApp) return;
        const mine = ++setupSeq;
        try {
          const [items, own] = await Promise.all([streamApp.setupCheck(), streamApp.settingsGet()]);
          let clips = true; // unknown (clip engine down): show every problem
          if (engines.find((e) => e.name === 'clip')?.state === 'running') {
            const s = await clip.get<{ this_pc?: string; streams?: { processor?: string } }>('/api/settings');
            clips = clipsRole(s.streams?.processor, s.this_pc);
          }
          if (mine === setupSeq) setupLine = setupSummary(items, { streams: own.streams, clips });
        } catch {
          if (mine === setupSeq) setupLine = null;
        }
        if (mine === setupSeq) render();
      };

      const onEngines = (list: EngineStatusLike[]): void => {
        engines = list;
        render();
        if (timer) void poll(); // an engine came or went: refresh the answers now
      };

      render();
      if (streamApp) {
        void streamApp.enginesStatus().then((list) => {
          engines = list;
          render();
          if (timer) void poll();
        }).catch(() => {});
        streamApp.onEnginesStatus(onEngines);
      }

      return {
        show() {
          void poll();
          void checkSetup();
          timer = setInterval(() => void poll(), POLL_MS);
        },
        hide() {
          if (timer) clearInterval(timer);
          timer = undefined;
          seq++; // drop an answer still on its way
          setupSeq++;
        },
      };
    },
  };
}

function cardNode(c: HomeCard, goTo: (id: ScreenId) => void): HTMLElement {
  const node = c.goTo ? el('button', `card home-card tone-${c.tone}`) : el('div', `card home-card tone-${c.tone}`);
  if (node instanceof HTMLButtonElement) {
    node.type = 'button';
    const target = c.goTo!;
    node.addEventListener('click', () => goTo(target));
  }
  node.dataset.card = c.id;
  node.append(el('h2', undefined, c.title), el('p', 'state', c.value));
  if (c.detail) for (const line of c.detail.split('\n')) node.append(el('p', 'muted', line));
  return node;
}
