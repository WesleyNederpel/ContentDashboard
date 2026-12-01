import { button, el } from '../dom.ts';
import type { ScreenDef } from '../router.ts';
import { streamApp } from '../streamapp.ts';

const STATE_TEXT: Record<string, string> = {
  none: 'You are up to date.',
  checking: 'Checking for updates...',
  downloading: 'Downloading an update...',
  ready: 'An update is ready. Restarting to install it.',
  waiting: 'An update is downloaded and will install as soon as the app is idle.',
  error: 'The update check failed.',
};

/** Settings: the Updates section (more sections arrive with later tasks). */
export const settingsScreen: ScreenDef = {
  id: 'settings',
  title: 'Settings',
  mount(root) {
    root.append(el('h1', undefined, 'Settings'));
    const api = streamApp;
    if (!api) return { show() {}, hide() {} };

    const section = el('div', 'updates');
    const version = el('p');
    const status = el('p');
    status.id = 'update-status';
    const notes = el('pre', 'muted');
    notes.hidden = true;
    const note = el('p', 'muted');
    const checkBtn = button('Check now', () => {
      note.textContent = '';
      void api.checkForUpdates();
    });
    const restartBtn = button('Restart now', () => {
      void api.restartToUpdate().then((r) => {
        note.textContent = r.installed
          ? ''
          : r.reason === 'live'
            ? 'Not now, a stream is live. It will install after the stream.'
            : `Not now, the app is busy (${r.reason || 'unknown'}). It will install when idle.`;
      });
    });
    restartBtn.hidden = true;
    section.append(el('h2', undefined, 'Updates'), version, status, notes, note, checkBtn, restartBtn);
    root.append(section);

    const render = ({ state, error, notes: text }: { state: string; error?: string; notes?: string }): void => {
      status.textContent = state === 'error' && error ? `The update check failed: ${error}` : (STATE_TEXT[state] ?? state);
      restartBtn.hidden = state !== 'ready' && state !== 'waiting';
      // Plain text only (textContent): release notes come from the network.
      notes.textContent = text && !restartBtn.hidden ? `What's new:\n${text}` : '';
      notes.hidden = !notes.textContent;
    };
    void api.version().then((v) => {
      version.textContent = `Version ${v}`;
      // The version also sits at the bottom of the sidebar, visible on every screen.
      const footer = el('p');
      footer.id = 'app-version';
      footer.textContent = `v${v}`;
      document.getElementById('sidebar')?.append(footer);
    });
    void api.updateStatus().then(render);
    api.onUpdateState(render);
    return { show() {}, hide() {} };
  },
};
