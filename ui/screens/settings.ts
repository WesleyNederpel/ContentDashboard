import { clip, EngineError, live } from '../api.ts';
import { button, el, externalLink } from '../dom.ts';
import type { EngineStatusLike } from '../engine-labels.ts';
import { createFeedback } from '../feedback.ts';
import type { ScreenDef } from '../router.ts';
import { streamApp, type StreamAppApi } from '../streamapp.ts';
import { obj, processorView, type Obj } from './activity-model.ts';
import { createPendingGuard, reviewEngineMessage } from './review-model.ts';
import type { SetupId, SetupItem } from '../../shell/setup-check.ts';
import { clipsRole, installFailureText, setupRows, type Roles } from './setup-model.ts';
import { browserBody, clipFolderText, discordView, donolinkView, keyBody, keyForm, streamerUpdate, KEY_PLATFORMS, type KeyFormView, type KeyPlatform } from './settings-model.ts';

const STATE_TEXT: Record<string, string> = {
  none: 'You are up to date.',
  checking: 'Checking for updates...',
  downloading: 'Downloading an update...',
  ready: 'An update is ready. Restarting to install it.',
  waiting: 'An update is downloaded and will install as soon as the app is idle.',
  error: 'The update check failed.',
};

const errText = (e: unknown): string => (e instanceof Error ? e.message : String(e));
/** Engine unreachable (status 0) reads as "not running", like the live half. */
const clipErr = (e: unknown): string => (e instanceof EngineError && e.status === 0 ? 'The clip engine is not running.' : errText(e));

/** The Updates section (since Task 10). */
function updatesSection(api: StreamAppApi): HTMLElement {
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
  return section;
}

/** A status chip; text only. */
function chip(text: string, tone: string): HTMLElement {
  return el('span', `state ${tone}`, text);
}

/** One key form: empty inputs (a saved value is never shown), "saved" placeholders, only filled fields are sent. */
function keyCard(view: KeyFormView, onSave: (body: Record<string, string>) => void, onLogin: (url: string) => void): HTMLElement {
  const card = el('div', 'settings-card');
  card.dataset.platform = view.platform;
  const form = el('form', 'settings-form');
  form.autocomplete = 'off';
  const inputs: HTMLInputElement[] = [];
  for (const f of view.fields) {
    const input = el('input');
    input.type = f.type;
    input.name = f.name;
    input.value = '';
    input.placeholder = f.placeholder;
    input.autocomplete = 'off';
    input.spellcheck = false;
    if (f.numeric) input.inputMode = 'numeric';
    inputs.push(input);
    const label = el('label');
    label.append(f.label, input);
    form.append(label);
  }
  const save = el('button', 'primary', 'Save');
  save.type = 'submit';
  const row = el('div', 'row-controls');
  row.append(save);
  if (view.login) {
    const url = view.login.url;
    const login = button(view.login.label, () => onLogin(url));
    login.disabled = !view.login.enabled;
    row.append(login);
  }
  form.append(row);
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    onSave(keyBody(Object.fromEntries(inputs.map((i) => [i.name, i.value]))));
  });
  const head = el('div', 'row-controls');
  head.append(el('h3', undefined, view.title), chip(view.status.text, view.status.tone));
  const lines = view.extra.map((t) => el('p', 'small-text', t));
  const setup = el('details');
  const ol = el('ol');
  for (const step of view.setup) ol.append(el('li', undefined, step));
  setup.append(el('summary', undefined, 'How to set it up'), ol);
  card.append(head, ...lines, setup, form);
  return card;
}

/** Settings: this PC (ClipEditor folder), the keys, Discord, browser posting and Updates. */
export const settingsScreen: ScreenDef = {
  id: 'settings',
  title: 'Settings',
  mount(root) {
    root.append(el('h1', undefined, 'Settings'));
    const api = streamApp;
    if (!api) return { show() {}, hide() {} };
    const bridge: StreamAppApi = api;
    const feedback = createFeedback();
    const { toast, confirm: ask } = feedback;
    const screen = el('div', 'settings-screen');
    root.append(screen, ...feedback.nodes);
    const guard = createPendingGuard();

    // ------------------------------------------------------------ This PC
    const pcBox = el('section', 'settings-box');
    const folderText = el('p');
    const folderNote = el('p', 'small-text');
    const pick = button('Change...', () => {
      if (!guard.begin('folder')) return;
      folderNote.textContent = '';
      pick.disabled = true;
      api
        .pickClipFolder()
        .then((r) => {
          folderNote.textContent = clipFolderText(r);
          folderNote.className = r.ok ? 'small-text' : 'small-text errors';
          if (r.ok) folderText.textContent = r.path;
        })
        .catch((e: unknown) => {
          folderNote.textContent = errText(e);
          folderNote.className = 'small-text errors';
        })
        .finally(() => {
          guard.end('folder');
          pick.disabled = false;
        });
    });
    // Roles: Streams (live engine) and Clips (processor).
    const roles: Roles = { streams: true, clips: true };
    const STREAMS_NOTE = 'Runs the live engine: credits and chat overlay for OBS.';
    const streamsInput = el('input');
    streamsInput.type = 'checkbox';
    const streamsLabel = el('label', 'switch');
    streamsLabel.append(streamsInput, el('b', undefined, 'Streams'));
    const streamsNote = el('p', 'muted small-text', STREAMS_NOTE);
    const clipsInput = el('input');
    clipsInput.type = 'checkbox';
    clipsInput.disabled = true;
    const clipsLabel = el('label', 'switch');
    clipsLabel.append(clipsInput, el('b', undefined, 'Clips'));
    const clipsNote = el('p', 'muted small-text');
    let clipRunning = false;
    let clipSettings: unknown = null;
    let clipWhy = '';

    const renderClips = (): void => {
      const v = processorView(clipSettings);
      clipsInput.checked = v.checked;
      clipsInput.disabled = !clipRunning || v.disabled || guard.keys.has('clips');
      clipsNote.textContent = clipRunning ? v.note : clipWhy || 'The clip engine is not running.';
    };
    const loadClipRole = async (): Promise<void> => {
      if (!clipRunning) return renderClips();
      try {
        clipSettings = await clip.get<unknown>('/api/settings');
        const o = obj(clipSettings);
        roles.clips = clipsRole(obj(o.streams).processor, o.this_pc);
      } catch {
        // keep what we knew
      }
      renderClips();
      renderSetup();
    };
    clipsInput.addEventListener('change', () => {
      const want = clipsInput.checked;
      if (!guard.begin('clips')) return;
      clipsInput.disabled = true;
      void (async () => {
        try {
          const { this_pc, ...streamSettings } = await clip.post<Obj>('/api/streams/settings', { processor: want });
          clipSettings = { ...obj(clipSettings), streams: streamSettings, this_pc };
          roles.clips = clipsRole(streamSettings.processor, this_pc);
          toast(want ? 'This PC now processes new streams' : 'Automatic processing is off');
        } catch (e) {
          toast(errText(e), true);
        } finally {
          guard.end('clips');
          renderClips();
          renderSetup();
        }
      })();
    });
    streamsInput.addEventListener('change', () => {
      const want = streamsInput.checked;
      if (!guard.begin('streams')) return;
      streamsInput.disabled = true;
      void (async () => {
        try {
          const r = await api.setStreams(want);
          if (!r.applied && r.reason === 'live') streamsNote.textContent = 'Live now: switches off after the stream.';
          else if (!r.applied) {
            streamsInput.checked = !want;
            streamsNote.textContent = r.reason ?? 'Could not change it.';
          } else streamsNote.textContent = STREAMS_NOTE;
          roles.streams = streamsInput.checked;
          // The other PC only reads this as a hint; a failure does not matter. A switch-off waiting for the stream keeps the
          // record until it applies (the shell clears it then).
          const update = streamerUpdate(r, want);
          if (clipRunning && update) void clip.post('/api/streams/settings', update).catch(() => {});
        } catch (e) {
          streamsInput.checked = !want;
          toast(errText(e), true);
        } finally {
          guard.end('streams');
          streamsInput.disabled = false;
        }
      })();
    });

    // Setup check
    const setupBox = el('div', 'setup-check');
    const setupList = el('div', 'rows');
    const setupMsg = el('p', 'muted small-text');
    const again = button('Check again', () => void runCheck());
    let setupItems: SetupItem[] = [];
    let installing: SetupId | null = null;
    const lines = new Map<SetupId, string[]>();
    const failures = new Map<SetupId, { error: string; manualUrl?: string }>();
    api.onSetupLine(({ id, line }) => {
      lines.set(id, [...(lines.get(id) ?? []), line].slice(-5));
      if (installing === id) renderSetup();
    });
    setupBox.append(el('h3', undefined, 'Setup check'), setupMsg, setupList, again);

    function renderSetup(): void {
      setupList.replaceChildren();
      for (const r of setupRows(setupItems, roles)) {
        const row = el('div', `row setup-row${r.muted ? ' muted' : ''}`);
        row.dataset.setup = r.id;
        const left = el('div');
        left.append(el('div', 'name', r.label), el('div', 'detail', r.detail));
        const fail = failures.get(r.id);
        if (fail) {
          left.append(el('div', 'detail errors', installFailureText(r.id, fail.error)));
          if (fail.manualUrl) left.append(externalLink('Install by hand', fail.manualUrl));
        }
        const out = lines.get(r.id);
        if (out?.length) left.append(el('pre', 'muted small-text', out.join('\n')));
        const right = el('div', 'value');
        right.append(chip(r.state === 'ok' ? 'OK' : r.state === 'missing' ? 'Missing' : 'Not needed', r.state === 'ok' ? 'ok' : r.state === 'missing' ? 'warn' : 'off'));
        if (r.action === 'install') {
          const b = button(installing === r.id ? 'Installing...' : 'Install', () => void install(r.id));
          b.disabled = installing !== null;
          right.append(b);
        } else if (r.action === 'manual' && r.manualUrl) right.append(externalLink('Install by hand', r.manualUrl));
        row.append(left, right);
        setupList.append(row);
      }
      again.disabled = installing !== null;
    }
    async function runCheck(): Promise<void> {
      setupMsg.textContent = 'Checking...';
      try {
        setupItems = await bridge.setupCheck();
        setupMsg.textContent = '';
      } catch (e) {
        setupMsg.textContent = errText(e);
      }
      renderSetup();
    }
    async function install(id: SetupId): Promise<void> {
      if (installing) return;
      installing = id;
      lines.delete(id);
      failures.delete(id);
      renderSetup();
      try {
        const r = await bridge.setupInstall(id);
        if (!r.ok) failures.set(id, { error: r.error, ...(r.manualUrl ? { manualUrl: r.manualUrl } : {}) });
        else lines.delete(id);
      } catch (e) {
        failures.set(id, { error: errText(e) });
      }
      installing = null;
      await runCheck();
    }

    pcBox.append(
      el('h2', undefined, 'This PC'),
      streamsLabel,
      streamsNote,
      clipsLabel,
      clipsNote,
      el('p', 'muted small-text', 'ClipEditor folder (the data folder of the clip engine on this PC):'),
      folderText,
      pick,
      folderNote,
      setupBox,
    );
    const showFolder = (): void => {
      api
        .settingsGet()
        .then((s) => {
          folderText.textContent = s.clipData ?? 'Not set';
          if (!guard.keys.has('streams')) {
            streamsInput.checked = s.streams;
            roles.streams = s.streams;
          }
        })
        .catch(() => {
          folderText.textContent = 'Unknown';
        });
      void loadClipRole();
      if (!installing) void runCheck();
    };

    // ------------------------------------------------------------ Keys, Discord, Browser posting
    const clipMsg = el('p', 'errors');
    clipMsg.hidden = true;
    const keysBox = el('section', 'settings-box');
    const clipKeys = el('div', 'settings-cards');
    const donoBox = el('div', 'settings-card');
    keysBox.append(el('h2', undefined, 'Keys'), el('p', 'muted small-text', 'Keys stay on this PC and are never shown again. A blank field keeps its saved value.'), clipKeys, donoBox);
    const discordBox = el('section', 'settings-box');
    const browserBox = el('section', 'settings-box');
    const clipParts = [clipKeys, discordBox, browserBox];
    screen.append(pcBox, clipMsg, keysBox, discordBox, browserBox, updatesSection(api));

    const cards = new Map<KeyPlatform, HTMLElement>();
    let clipStatus: Obj = {};
    let discordData: unknown = null;

    function setCard(view: KeyFormView): void {
      const card = keyCard(view, (body) => void save(view, body), openLogin);
      const old = cards.get(view.platform);
      if (old) old.replaceWith(card);
      else clipKeys.append(card);
      cards.set(view.platform, card);
    }
    const openLogin = (url: string): void => void window.open(url, '_blank'); // the shell opens the login page in the system browser

    async function save(view: KeyFormView, body: Record<string, string>): Promise<void> {
      if (Object.keys(body).length === 0) return toast('Nothing to save: fill in at least one field.', true);
      const key = `save-${view.platform}`;
      if (!guard.begin(key)) return;
      try {
        const answer = await clip.post<unknown>(view.route, body);
        toast(`${view.title} saved`);
        if (view.platform === 'discord') await loadDiscord();
        else {
          clipStatus = obj(answer);
          setCard(keyForm(view.platform, clipStatus[view.platform]));
        }
      } catch (e) {
        toast(errText(e), true);
      } finally {
        guard.end(key);
      }
    }

    async function loadDiscord(): Promise<void> {
      try {
        discordData = await clip.get<unknown>('/api/discord');
        setCard(keyForm('discord', discordData));
        renderDiscord(null);
      } catch (e) {
        renderDiscord(clipErr(e));
      }
    }

    function renderDiscord(error: string | null): void {
      discordBox.replaceChildren(el('h2', undefined, 'Discord'));
      if (error) return void discordBox.append(el('p', 'errors', error));
      const v = discordView(discordData);
      const on = el('input');
      on.type = 'checkbox';
      on.checked = v.on;
      const label = el('label', 'switch');
      label.append(on, el('b', undefined, 'On'));
      on.addEventListener('change', () => {
        const want = on.checked;
        if (!guard.begin('discord-on')) return;
        on.disabled = true;
        clip
          .post('/api/discord', { on: want })
          .then(() => toast(`Discord ${want ? 'on' : 'off'}`))
          .catch((e: unknown) => toast(errText(e), true))
          .finally(() => {
            guard.end('discord-on');
            void loadDiscord();
          });
      });
      const test = button('Send test message', () => {
        if (!guard.begin('discord-test')) return;
        clip
          .post('/api/discord/test', {})
          .then(() => toast('Test message sent'))
          .catch((e: unknown) => toast(errText(e), true))
          .finally(() => guard.end('discord-test'));
      });
      test.disabled = !v.canTest;
      const row = el('div', 'row-controls');
      row.append(chip(v.status, v.tone), label, test);
      discordBox.append(
        row,
        el('p', 'muted small-text', 'The bot runs on the processor PC and keeps the clip engine running in the background. The token, channel and user ID are saved under Keys.'),
        el('p', 'muted small-text', 'After changing the token, channel or user ID, switch Discord off and on again.'),
      );
    }

    async function loadBrowser(): Promise<void> {
      browserBox.replaceChildren(el('h2', undefined, 'Browser posting'));
      let bp: Obj;
      try {
        bp = obj(obj(await clip.get<unknown>('/api/queue')).browser_posting);
      } catch (e) {
        return void browserBox.append(el('p', 'errors', clipErr(e)));
      }
      const on = el('input');
      on.type = 'checkbox';
      on.checked = bp.on === true;
      const label = el('label', 'switch');
      label.append(on, el('b', undefined, 'Claude posts in the browser'));
      const handle = (name: string, text: string): [HTMLLabelElement, HTMLInputElement] => {
        const input = el('input');
        input.type = 'text';
        input.autocomplete = 'off';
        input.value = typeof bp[name] === 'string' ? (bp[name] as string) : '';
        const l = el('label');
        l.append(text, input);
        return [l, input];
      };
      const [tl, tiktok] = handle('tiktok', 'TikTok handle');
      const [yl, youtube] = handle('youtube', 'YouTube channel');
      const save = el('button', 'primary', 'Save');
      save.type = 'submit';
      const form = el('form', 'settings-form');
      form.append(label, el('p', 'muted small-text', 'TikTok and YouTube are scheduled by Claude in Chrome, after your OK for today; Instagram keeps its own times.'), tl, yl, save);
      form.addEventListener('submit', (e) => {
        e.preventDefault();
        if (!guard.begin('browser')) return;
        const body = browserBody(on.checked, tiktok.value, youtube.value);
        clip
          .post('/api/queue/browser', body)
          .then(() => {
            toast(`Browser posting ${body.on ? 'on' : 'off'}`);
            return loadBrowser();
          })
          .catch((err: unknown) => toast(errText(err), true))
          .finally(() => guard.end('browser'));
      });
      browserBox.append(form);
    }

    async function loadClip(): Promise<void> {
      const [settings] = await Promise.allSettled([clip.get<unknown>('/api/settings'), loadDiscord(), loadBrowser()]);
      if (settings.status === 'fulfilled') {
        clipStatus = obj(obj(settings.value).platforms);
        for (const p of KEY_PLATFORMS) if (p !== 'discord') setCard(keyForm(p, clipStatus[p]));
        // Discord's card keeps its place after the others.
        const dc = cards.get('discord');
        if (dc) clipKeys.append(dc);
      } else {
        clipKeys.replaceChildren(el('p', 'errors', clipErr(settings.reason)));
        cards.clear();
      }
    }

    // ------------------------------------------------------------ DonoLink (live engine)
    function renderDono(state: string | undefined, info: unknown, error: string | null): void {
      donoBox.replaceChildren();
      const head = el('div', 'row-controls');
      head.append(el('h3', undefined, 'DonoLink'));
      if (error) return void donoBox.append(head, el('p', 'errors', error));
      const v = donolinkView(state, info);
      head.append(chip(v.label, v.tone));
      donoBox.append(head);
      if (v.detail) donoBox.append(el('p', 'muted small-text', v.detail));
      const run = async (fn: () => Promise<unknown>, done: string): Promise<void> => {
        if (!guard.begin('donolink')) return;
        try {
          const a = obj(await fn());
          toast(done);
          renderDono(typeof a.donolink === 'string' ? a.donolink : state, a.donolinkInfo, null);
        } catch (e) {
          toast(errText(e), true);
        } finally {
          guard.end('donolink');
        }
      };
      if (v.showForm) {
        const input = el('input');
        input.type = 'password';
        input.autocomplete = 'off';
        input.spellcheck = false;
        const label = el('label');
        label.append('API key', input);
        const save = el('button', 'primary', 'Save');
        save.type = 'submit';
        const form = el('form', 'settings-form');
        const hint = el('p', 'muted small-text');
        hint.append('Create a key at ', externalLink('donolink.nl/dashboard/settings', 'https://donolink.nl/dashboard/settings'), ' with the permissions activity:read and donations:read.');
        form.append(label, save, hint);
        form.addEventListener('submit', (e) => {
          e.preventDefault();
          const key = input.value.trim();
          if (key) void run(() => live.post('/api/donolink/key', { key }), 'DonoLink key saved');
          else toast('Nothing to save: fill in the API key.', true);
        });
        donoBox.append(form);
      }
      if (v.canRemove) {
        donoBox.append(
          button('Remove', () => {
            void ask([el('p', undefined, 'Remove the DonoLink key?')], 'Remove').then((ok) => {
              if (ok) void run(() => live.del('/api/donolink/key'), 'DonoLink key removed');
            });
          }),
        );
      }
    }

    async function loadLive(): Promise<void> {
      try {
        const s = obj(await live.get<unknown>('/api/status'));
        renderDono(typeof s.donolink === 'string' ? s.donolink : undefined, s.donolinkInfo, null);
      } catch (e) {
        renderDono(undefined, null, e instanceof EngineError && e.status === 0 ? 'The live engine is not running.' : errText(e));
      }
    }

    // ------------------------------------------------------------ engines
    let clipUp = false;
    let liveUp = false;
    const onEngines = (engines: EngineStatusLike[]): void => {
      const c = engines.find((e) => e.name === 'clip');
      const l = engines.find((e) => e.name === 'live');
      const nowClip = c?.state === 'running';
      clipRunning = nowClip;
      clipWhy = reviewEngineMessage(engines, { inSettings: true }) ?? '';
      const nowLive = l?.state === 'running';
      // The clip half says why it is unavailable; the folder picker above is the way out of "not configured".
      clipMsg.hidden = nowClip;
      const why = reviewEngineMessage(engines, { inSettings: true });
      clipMsg.textContent = why ? `${why} Keys, Discord and Browser posting need it.` : '';
      for (const part of clipParts) part.hidden = !nowClip;
      if (nowClip && !clipUp) {
        void loadClip();
        void loadClipRole();
      } else renderClips();
      if (!nowLive) {
        donoBox.replaceChildren(el('h3', undefined, 'DonoLink'), el('p', 'errors', `The live engine is not running.${l?.reason ? ` ${l.reason}` : ''}`));
      } else if (!liveUp) void loadLive();
      clipUp = nowClip;
      liveUp = nowLive;
    };
    for (const part of clipParts) part.hidden = true;
    api.onEnginesStatus(onEngines);
    void api.enginesStatus().then(onEngines);

    return {
      show() {
        showFolder();
        // Fresh data on every visit; typed text in an open form is only lost when the screen is shown again.
        if (clipUp) void loadClip();
        if (liveUp) void loadLive();
      },
      hide() {},
    };
  },
};
