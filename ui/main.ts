import { engineCardText, type EngineStatusLike } from './engine-labels.ts';

const SCREENS = [
  'Home',
  'Live',
  'Review',
  'Activity',
  'Videos & Posting',
  'Stats',
  'Library',
  'Settings',
] as const;

const sidebar = document.getElementById('sidebar')!;
const content = document.getElementById('content')!;

const buttons = new Map<string, HTMLButtonElement>();
const panels = new Map<string, HTMLElement>();

function show(name: string): void {
  for (const [key, button] of buttons) {
    button.classList.toggle('active', key === name);
    button.setAttribute('aria-current', key === name ? 'page' : 'false');
  }
  for (const [key, panel] of panels) panel.hidden = key !== name;
}

for (const name of SCREENS) {
  const button = document.createElement('button');
  button.type = 'button';
  button.textContent = name;
  button.addEventListener('click', () => show(name));
  sidebar.append(button);
  buttons.set(name, button);

  const panel = document.createElement('section');
  panel.className = 'panel';
  const title = document.createElement('h1');
  title.textContent = name;
  panel.append(title);
  content.append(panel);
  panels.set(name, panel);
}

show(SCREENS[0]);

// ---- Settings -> Updates ----
interface StreamAppApi {
  version(): Promise<string>;
  updateStatus(): Promise<{ state: string; error: string; notes: string }>;
  checkForUpdates(): Promise<void>;
  restartToUpdate(): Promise<{ installed: boolean; reason: string }>;
  onUpdateState(cb: (s: { state: string; error?: string; notes?: string }) => void): void;
  enginesStatus(): Promise<EngineStatusLike[]>;
  onEnginesStatus(cb: (engines: EngineStatusLike[]) => void): void;
}

const api = (window as unknown as { streamApp?: StreamAppApi }).streamApp;

const STATE_TEXT: Record<string, string> = {
  none: 'You are up to date.',
  checking: 'Checking for updates...',
  downloading: 'Downloading an update...',
  ready: 'An update is ready. Restarting to install it.',
  waiting: 'An update is downloaded and will install as soon as the app is idle.',
  error: 'The update check failed.',
};

function setupUpdates(settings: HTMLElement): void {
  if (!api) return;
  const section = document.createElement('div');
  section.className = 'updates';
  const heading = document.createElement('h2');
  heading.textContent = 'Updates';
  const version = document.createElement('p');
  const status = document.createElement('p');
  status.id = 'update-status';
  const notes = document.createElement('pre');
  notes.className = 'muted';
  notes.hidden = true;
  const note = document.createElement('p');
  note.className = 'muted';
  const checkBtn = document.createElement('button');
  checkBtn.type = 'button';
  checkBtn.textContent = 'Check now';
  const restartBtn = document.createElement('button');
  restartBtn.type = 'button';
  restartBtn.textContent = 'Restart now';
  restartBtn.hidden = true;
  section.append(heading, version, status, notes, note, checkBtn, restartBtn);
  settings.append(section);

  const render = ({ state, error, notes: text }: { state: string; error?: string; notes?: string }): void => {
    status.textContent = state === 'error' && error ? `The update check failed: ${error}` : (STATE_TEXT[state] ?? state);
    restartBtn.hidden = state !== 'ready' && state !== 'waiting';
    // Plain text only (textContent): release notes come from the network.
    notes.textContent = text && !restartBtn.hidden ? `What's new:
${text}` : '';
    notes.hidden = !notes.textContent;
  };
  void api.version().then((v) => {
    version.textContent = `Version ${v}`;
    // The version also sits at the bottom of the sidebar, visible on every screen.
    const footer = document.createElement('p');
    footer.id = 'app-version';
    footer.textContent = `v${v}`;
    sidebar.append(footer);
  });
  void api.updateStatus().then(render);
  api.onUpdateState(render);

  checkBtn.addEventListener('click', () => {
    note.textContent = '';
    void api.checkForUpdates();
  });
  restartBtn.addEventListener('click', () => {
    void api.restartToUpdate().then((r) => {
      note.textContent = r.installed
        ? ''
        : r.reason === 'live'
          ? 'Not now, a stream is live. It will install after the stream.'
          : `Not now, the app is busy (${r.reason || 'unknown'}). It will install when idle.`;
    });
  });
}

setupUpdates(panels.get('Settings')!);

// ---- Home: engine cards; Live: the live engine's panel ----
const PANEL_URL = 'http://127.0.0.1:4790/paneel';

function setupEngines(home: HTMLElement, live: HTMLElement): void {
  const cards = document.createElement('div');
  cards.className = 'cards';
  home.append(cards);

  const message = document.createElement('p');
  message.className = 'muted live-message';
  const frame = document.createElement('iframe');
  frame.className = 'live-frame';
  frame.title = 'Live panel';
  frame.setAttribute('sandbox', 'allow-scripts allow-same-origin allow-forms');
  frame.hidden = true;
  live.append(message, frame);

  const render = (engines: EngineStatusLike[]): void => {
    cards.replaceChildren();
    for (const engine of engines) {
      const t = engineCardText(engine);
      const card = document.createElement('div');
      card.className = `card ${engine.state}`;
      card.dataset.engine = engine.name;
      const title = document.createElement('h2');
      title.textContent = t.title;
      const state = document.createElement('p');
      state.className = 'state';
      state.textContent = t.label;
      card.append(title, state);
      if (t.reason) {
        const reason = document.createElement('p');
        reason.className = 'muted';
        reason.textContent = t.reason;
        card.append(reason);
      }
      cards.append(card);
    }
    if (engines.length === 0) {
      const none = document.createElement('p');
      none.className = 'muted';
      none.textContent = 'No engines have started yet.';
      cards.append(none);
    }
    const liveEngine = engines.find((e) => e.name === 'live');
    const running = liveEngine?.state === 'running';
    if (running) {
      // Set src only once so a status update does not reload the panel.
      if (frame.getAttribute('src') !== PANEL_URL) frame.src = PANEL_URL;
    } else {
      frame.removeAttribute('src');
    }
    frame.hidden = !running;
    message.hidden = running;
    message.textContent = liveEngine
      ? `The live engine is not running (${engineCardText(liveEngine).label.toLowerCase()}). The panel appears here when it is.`
      : 'The live engine is starting. The panel appears here when it is running.';
  };

  render([]);
  if (!api) return;
  void api.enginesStatus().then(render);
  api.onEnginesStatus(render);
}

setupEngines(panels.get('Home')!, panels.get('Live')!);
