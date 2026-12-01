import { clip, clipMediaUrl, EngineError } from '../api.ts';
import { chart, destroyChart, token, type ChartInstance } from '../charts.ts';
import { button, el, externalLink } from '../dom.ts';
import { safeUrl } from '../url.ts';
import type { EngineStatusLike } from '../engine-labels.ts';
import { createFeedback } from '../feedback.ts';
import type { ScreenDef, ScreenId } from '../router.ts';
import { streamApp } from '../streamapp.ts';
import {
  activityRows,
  arr,
  candidateRows,
  detailKind,
  fetchHere,
  fetchToast,
  fetchView,
  hms,
  momentRows,
  obj,
  parseVodInput,
  pollDelay,
  processBody,
  processorView,
  resumeHere,
  str,
  STREAM_KICK_MS,
  STREAM_POLL_MS,
  streamChip,
  streamList,
  twitchAt,
  twitchConnected,
  type ActivityRow,
  type CandidateRow,
  type EstimateView,
  type MomentRow,
  type Obj,
  type StreamItem,
} from './activity-model.ts';
import { createPendingGuard, reviewEngineMessage } from './review-model.ts';

const enc = encodeURIComponent;
const PROBE_MS = 10_000;

/** "The clip engine is not running" for an unreachable engine, otherwise what went wrong. */
const failText = (what: string, e: unknown): string =>
  e instanceof EngineError && e.status === 0 ? 'The clip engine is not running.' : `${what}: ${e instanceof Error ? e.message : String(e)}`;

const chipNode = (text: string, cls: string, title: string): HTMLElement => {
  const c = el('span', `chip clip ${cls}`, text);
  c.title = title;
  return c;
};

function extLink(href: string, label: string, cls = 'small-link'): HTMLAnchorElement {
  const a = el('a', cls, label);
  a.href = href;
  a.target = '_blank'; // the shell hands twitch.tv/videos pages to the system browser
  a.rel = 'noopener';
  return a;
}

/** Whether the audio of a stream is on this PC: the engine answers 404 when it is on the PC that processed the stream. */
function probeAudio(vod: string): Promise<boolean> {
  return new Promise((resolve) => {
    const a = new Audio();
    const done = (ok: boolean): void => {
      clearTimeout(t);
      a.removeAttribute('src');
      a.load();
      resolve(ok);
    };
    const t = setTimeout(() => done(false), PROBE_MS);
    a.preload = 'metadata';
    a.addEventListener('loadedmetadata', () => done(true), { once: true });
    a.addEventListener('error', () => done(false), { once: true });
    a.src = clipMediaUrl('audio', vod);
  });
}

/** Activity: each Twitch stream and the inbox, step by step; the open stream's candidates, picks and fetched clips. */
export function createActivityScreen(goTo: (id: ScreenId) => void): ScreenDef {
  return {
    id: 'activity',
    title: 'Activity',
    mount(root) {
      const fb = createFeedback();
      const toast = fb.toast;

      root.append(el('h1', undefined, 'Activity'));
      const message = el('p', 'review-message');
      message.hidden = true;

      // ---- controls
      const procInput = el('input');
      procInput.type = 'checkbox';
      const procLabel = el('label', 'switch');
      procLabel.append(procInput, el('span', undefined, 'Process streams on this PC'));
      const procNote = el('p', 'muted small-text');
      const latest = button('Process latest stream', () => void processStream('latest', latest));
      latest.className = 'primary';
      const link = el('input');
      link.type = 'text';
      link.placeholder = 'Twitch VOD link or number';
      link.autocomplete = 'off';
      link.setAttribute('aria-label', 'Twitch VOD link or number');
      const go = el('button', undefined, 'Process');
      go.type = 'submit';
      const form = el('form', 'inline-form');
      form.append(link, go);
      const controlsMsg = el('div', 'errors');
      const controls = el('div', 'activity-box');
      const controlRow = el('div', 'row-controls');
      controlRow.append(latest, form);
      controls.append(procLabel, procNote, controlRow, controlsMsg);

      const listBox = el('div', 'activity-box');
      const detailBox = el('div', 'activity-box');
      detailBox.hidden = true;
      const body = el('div', 'activity-screen');
      body.append(controls, listBox, detailBox);
      root.append(message, body, ...fb.nodes);

      // ---- state
      const guard = createPendingGuard();
      const audioHere = new Map<string, boolean>(); // only a yes is kept: a 404 is asked again
      let engines: EngineStatusLike[] = [];
      let enginesKnown = false;
      let settings: unknown = null;
      let streams: StreamItem[] = [];
      let rawRows: unknown = [];
      let claude: boolean | null = null;
      let loadError: string | null = null;
      let sel: string | null = null;
      let cand: string | null = null;
      let listSig = '';
      let detailSig = '';
      let kick: { vod: string; status: string | undefined; until: number } | null = null;
      let rendering = false; // the open stream has a clip being rendered: keep polling its detail
      let shown = false;
      let seq = 0;
      let rowsSeq = 0;
      let timer: ReturnType<typeof setTimeout> | undefined;
      let rowsTimer: ReturnType<typeof setInterval> | undefined;
      let chartCanvas: HTMLCanvasElement | null = null;
      let chartInst: ChartInstance | null = null;

      const engineMsg = (): string | null => (enginesKnown ? reviewEngineMessage(engines) : null);
      const showMsg = (text: string): void => void (controlsMsg.textContent = text);

      /** One request at a time per key: the button stays disabled until the engine answers. */
      async function guarded(key: string, btn: HTMLButtonElement | HTMLInputElement | null, fn: () => Promise<void>): Promise<void> {
        if (!guard.begin(key)) return;
        if (btn) btn.disabled = true;
        try {
          await fn();
        } finally {
          guard.end(key);
          if (btn?.isConnected) btn.disabled = false;
        }
      }

      // ---------------------------------------------------------- controls
      function renderControls(): void {
        const v = processorView(settings);
        procInput.checked = v.checked;
        procInput.disabled = v.disabled;
        procNote.textContent = v.note;
        latest.title = v.latestEnabled ? '' : 'Connect Twitch in Settings first';
        latest.disabled = !v.latestEnabled || guard.keys.has('process');
      }

      async function loadSettings(): Promise<void> {
        if (engineMsg()) return;
        showMsg('');
        try {
          settings = await clip.get<unknown>('/api/settings');
        } catch (e) {
          showMsg(failText('Could not load the settings', e));
        }
        renderControls();
      }

      procInput.addEventListener('change', () => {
        const want = procInput.checked;
        showMsg('');
        void guarded('processor', procInput, async () => {
          try {
            const { this_pc, ...streamSettings } = await clip.post<Obj>('/api/streams/settings', { processor: want });
            settings = { ...obj(settings), streams: streamSettings, this_pc };
            toast(want ? 'This PC now processes new streams' : 'Automatic processing is off');
          } catch (e) {
            showMsg(e instanceof Error ? e.message : String(e));
            toast(e instanceof Error ? e.message : String(e), true);
          }
          renderControls();
        });
      });

      form.addEventListener('submit', (e) => {
        e.preventDefault();
        const parsed = parseVodInput(link.value);
        if ('error' in parsed) {
          showMsg(parsed.error);
          return toast(parsed.error, true);
        }
        void processStream(parsed, go).then(() => {
          if (!controlsMsg.textContent) link.value = '';
        });
      });

      // ---------------------------------------------------------- the list
      function renderList(): void {
        const rows = activityRows(rawRows, streams, claude);
        const sig = JSON.stringify([rows, sel]);
        if (sig === listSig) return;
        listSig = sig;
        const had = document.activeElement instanceof HTMLElement ? document.activeElement.closest<HTMLElement>('li[data-key]') : null;
        const focusAt = had ? [had.dataset.key, document.activeElement?.matches('[data-retry]') ? '[data-retry]' : '.row-open'] : null;
        if (!rows.length) {
          const empty = el('p', 'empty muted');
          if (twitchConnected(settings)) empty.textContent = 'Nothing yet. A stream shows up here by itself after it has ended (when processing is switched on above), or press Process latest stream.';
          else {
            empty.append('Nothing yet, and Twitch is not connected. ');
            empty.append(button('Connect Twitch in Settings', () => goTo('settings')), ' or paste a VOD link above.');
          }
          listBox.replaceChildren(empty);
          return;
        }
        const ul = el('ul', 'activity');
        for (const r of rows) ul.append(rowNode(r));
        listBox.replaceChildren(ul);
        if (focusAt) listBox.querySelector<HTMLElement>(`li[data-key="${CSS.escape(String(focusAt[0]))}"] ${focusAt[1]}`)?.focus();
      }

      function rowNode(r: ActivityRow): HTMLElement {
        const selected = r.selectable && r.id === sel;
        const li = el('li', `${r.selectable ? 'pick' : ''}${selected ? ' sel' : ''}`.trim());
        li.dataset.key = r.key;
        const head = el('div', 'row-head');
        if (r.selectable) {
          const open = el('button', 'row-open', r.title);
          open.type = 'button';
          open.setAttribute('aria-expanded', String(selected));
          head.append(open);
        } else head.append(el('span', 'row-title', r.title));
        if (r.meta) head.append(el('span', 'muted small-text', r.meta));
        const steps = el('ol', 'steps');
        for (const s of r.steps) {
          const li2 = el('li', s.state === 'todo' ? undefined : s.state, s.state === 'past' ? `✓ ${s.label}` : s.label);
          if (s.state === 'now') li2.setAttribute('aria-current', 'step');
          steps.append(li2);
        }
        const state = el('div', 'row-state');
        if (r.wait === 'on') state.append(el('span', 'claude-on', 'Claude is on it'));
        else if (r.wait === 'waiting') state.append(el('span', 'claude-wait', 'Waiting for Claude (open a session)'));
        if (r.error) state.append(el('span', 'errors', r.error));
        if (r.retry) {
          const retry = button('Retry', () => void retryRow(r, retry));
          retry.className = 'small primary';
          retry.dataset.retry = '';
          state.append(retry);
        }
        li.append(head, steps, state);
        if (r.selectable) li.addEventListener('click', (e) => void (!(e.target as HTMLElement).closest('[data-retry]') && selectStream(r.id)));
        return li;
      }

      function selectStream(vod: string): void {
        if (vod === sel) return;
        sel = vod;
        cand = null;
        detailSig = '';
        renderList();
        void loadDetail(seq);
      }

      async function retryRow(r: ActivityRow, btn: HTMLButtonElement): Promise<void> {
        if (r.retry === 'fetch') return fetchStream(streams.find((s) => s.vod === r.id)?.vod ?? r.id, btn);
        if (r.retry === 'intake') return processStream({ id: r.id }, btn);
        await guarded(`retry/${r.key}`, btn, async () => {
          let sent = 0; // preview: the Retry route once per failed clip / inbox entry
          for (const id of r.failed) {
            const path = r.kind === 'stream' ? `/api/streams/${enc(r.id)}/clips/${enc(id)}/retry` : `/api/inbox-clips/${enc(id)}/retry`;
            try {
              await clip.post(path);
              sent++;
            } catch (e) {
              toast(e instanceof Error ? e.message : String(e), true);
            }
          }
          if (sent) toast(`${sent} preview${sent === 1 ? '' : 's'} sent back to Claude`);
          listSig = detailSig = '';
          await refresh();
        });
      }

      // ---------------------------------------------------------- start a stream, fetch
      const kickActive = (): boolean => {
        if (!kick) return false;
        const cur = streams.find((s) => s.vod === kick!.vod);
        if (!cur || cur.status !== kick.status || Date.now() > kick.until) {
          kick = null;
          return false;
        }
        return true;
      };

      async function processStream(what: Parameters<typeof processBody>[0], btn: HTMLButtonElement): Promise<void> {
        await guarded('process', btn, async () => {
          showMsg('');
          const asked = typeof what === 'object' && 'id' in what ? what.id : undefined;
          const before = asked ? streams.find((s) => s.vod === asked)?.status : undefined;
          try {
            const r = await clip.post<{ vod: string; started: boolean }>('/api/streams/process', processBody(what));
            const old = r.vod === asked ? before : streams.find((s) => s.vod === r.vod)?.status; // "latest": look the id up
            if (r.started) kick = { vod: r.vod, status: old, until: Date.now() + STREAM_KICK_MS };
            toast(r.started ? `Started processing stream ${r.vod}` : `Stream ${r.vod} is already being processed`, !r.started);
            sel = r.vod;
            cand = null;
            detailSig = listSig = '';
            await refresh();
          } catch (e) {
            const text = e instanceof Error ? e.message : String(e);
            showMsg(text);
            toast(text, true);
          }
        });
        renderControls();
      }

      async function fetchStream(vod: string, btn: HTMLButtonElement): Promise<void> {
        await guarded(`fetch/${vod}`, btn, async () => {
          try {
            const r = await clip.post<{ fetch?: string }>(`/api/streams/${enc(vod)}/fetch`, {});
            const t = fetchToast(r.fetch);
            toast(t.text, t.error);
            kick = { vod, status: streams.find((s) => s.vod === vod)?.status, until: Date.now() + STREAM_KICK_MS };
            detailSig = listSig = '';
            await refresh();
          } catch (e) {
            toast(e instanceof Error ? e.message : String(e), true);
          }
        });
      }

      // ---------------------------------------------------------- the open stream
      async function loadDetail(mine: number): Promise<void> {
        const vod = sel;
        if (!vod) {
          rendering = false;
          clearChart();
          detailBox.hidden = true;
          return;
        }
        let s: Obj;
        try {
          s = obj(await clip.get<unknown>(`/api/streams/${enc(vod)}`));
        } catch (e) {
          if (vod !== sel || mine !== seq || !shown) return;
          detailBox.hidden = false;
          detailBox.replaceChildren(el('p', 'errors', failText('Could not load this stream', e)));
          detailSig = '';
          return;
        }
        // a stream stays at editing/previews while one of its clips renders: the list's status cannot say, the clips can
        rendering = Object.values(obj(s.clips)).some((c) => obj(c).state === 'rendering' || obj(c).state === 'feedback'); // feedback: the next version is about to render
        const sig = JSON.stringify(s);
        if (sig === detailSig) return; // nothing new: keep the chart and any playing audio
        const listen = ['candidates', 'moments', 'picked'].includes(str(s.status)) && arr(s.candidates).length ? await hasAudio(vod) : false;
        if (vod !== sel || mine !== seq || !shown) return; // selection or screen changed meanwhile
        detailSig = sig;
        renderDetail(s, listen);
      }

      async function hasAudio(vod: string): Promise<boolean> {
        if (audioHere.get(vod)) return true;
        const ok = await probeAudio(vod);
        if (ok) audioHere.set(vod, true);
        return ok;
      }

      function clearChart(): void {
        if (chartCanvas) destroyChart(chartCanvas);
        chartCanvas = null;
        chartInst = null;
      }

      function renderDetail(s: Obj, listen: boolean): void {
        clearChart();
        const vod = str(s.vod);
        const status = str(s.status);
        const kind = detailKind(s);
        const cands = candidateRows(s);
        const chip = streamChip(status);
        const head = el('div', 'toolbar');
        head.append(el('h2', undefined, str(s.title) || vod), chipNode(chip.text, chip.cls, chip.title));
        const duration = Number(s.duration);
        const meta = el('p', 'muted');
        meta.append(
          `${str(s.date)} · ${duration ? hms(duration) : 'length unknown'} · ${cands.length} candidate${cands.length === 1 ? '' : 's'}${str(s.processor) ? ` · processed on ${str(s.processor)}` : ''} · `,
          extLink(safeUrl(s.url) || twitchAt(vod, 0).replace(/\?.*$/, ''), 'open the VOD', ''),
        );
        const parts: Node[] = [head, meta];
        for (const w of Array.isArray(s.warnings) ? s.warnings : []) parts.push(el('div', 'warn small-text', str(w)));

        let wired: { id: string; start: number; end: number }[] = [];
        let withChart = false;
        const curve = Array.isArray(s.curve) ? s.curve.map(Number) : [];
        const chartBox = (): HTMLElement => {
          const box = el('div', 'chart');
          chartCanvas = el('canvas');
          box.append(chartCanvas);
          return box;
        };
        const noAudio = (): HTMLElement => el('p', 'muted small-text', 'The audio of this stream is on another PC, so Listen is not available here. Watch on Twitch works everywhere.');

        if (kind === 'candidates') {
          wired = cands;
          if (!cands.length) parts.push(el('p', 'empty muted', 'This stream was processed, but no moments stood out. Nothing to pick from.'));
          else {
            if (curve.length) {
              withChart = true;
              parts.push(chartBox(), el('p', 'muted small-text', 'Activity during the stream; the shaded parts are candidate moments. Click one to jump to it in the table.'));
            } else parts.push(el('p', 'muted', 'No activity curve was saved for this stream.'));
            if (!listen) parts.push(noAudio());
            parts.push(candidatesTable(vod, cands, listen));
          }
        } else if (kind === 'moments') {
          const v = momentRows(s);
          wired = v.kept.flatMap((m) => cands.filter((c) => c.id === m.id));
          const nPicked = v.picked;
          if (status === 'picked') {
            const p = el('p', 'empty');
            p.append(el('b', undefined, 'Waiting for the fetch.'), ` ${nPicked} moment${nPicked === 1 ? '' : 's'} picked. `);
            if (s.running === true) p.append('The fetch is starting.');
            else if (fetchHere(s)) p.append('It starts by itself.');
            else p.append('Fetch runs on ', el('b', undefined, str(s.processor)), ', where this stream was processed.');
            parts.push(p);
          } else if (v.kept.length) parts.push(el('p', 'muted small-text', "Claude's verdicts, best TikTok estimate first. Every kept moment is fetched by itself."));
          if (!v.kept.length) parts.push(el('p', 'empty muted', 'Claude kept nothing from this stream.'));
          else {
            if (curve.length) {
              withChart = true;
              parts.push(chartBox());
            }
            if (!listen) parts.push(noAudio());
            parts.push(momentsTable(vod, v.kept, listen));
          }
          if (v.skipped.length) parts.push(skippedList(vod, v.skipped));
        } else if (kind === 'fetch') parts.push(...fetchBody(s));
        else if (kind === 'fetch-failed') {
          parts.push(el('p', 'errors', `Fetching failed: ${status.replace(/^failed:\s*fetch:\s*/, '') || 'unknown error'}`));
          if (fetchHere(s)) {
            const b = actionButton('Try again', 'primary', () => void fetchStream(vod, b));
            parts.push(paragraph(undefined, b, ' ', el('span', 'muted small-text', 'Downloads the moments that are still missing.')));
          } else parts.push(paragraph('muted', 'Fetch runs on ', el('b', undefined, str(s.processor)), ', where this stream was processed. Try again there.'));
        } else if (kind === 'failed') {
          parts.push(el('p', 'errors', `Processing failed: ${status.replace(/^failed:\s*/, '') || 'unknown error'}`));
          const b = actionButton('Try again', 'primary', () => void processStream({ id: vod }, b));
          parts.push(paragraph(undefined, b, ' ', el('span', 'muted small-text', 'Picks up where it stopped.')));
        } else if (kind === 'skipped') parts.push(el('p', 'empty muted', `This stream was skipped: ${status.replace(/^skipped:\s*/, '')}. Nothing to show.`));
        else if (kind === 'stopped') {
          // The run lock is per PC. Resume only when nobody else can be running it: two runs on one OneDrive-synced state would trample each other.
          if (resumeHere(s)) {
            const b = actionButton('Resume', 'primary', () => void processStream({ id: vod }, b));
            parts.push(paragraph('empty', 'Stopped (PC off or crashed?) — Resume continues where it stopped. Status: ', el('b', undefined, status), '.'), paragraph(undefined, b));
          } else parts.push(paragraph('empty', 'Being processed on ', el('b', undefined, str(s.processor)), ', or stopped there. Status: ', el('b', undefined, status), '. Resume it on that PC.'));
        } else if (kind === 'busy') {
          const what =
            status === 'transcribing'
              ? 'Still transcribing this stream, which can take a while for a long one.'
              : status === 'signals'
                ? 'Still working out the exciting moments.'
                : status === 'downloading'
                  ? 'Still downloading the audio and viewer clips.'
                  : 'Waiting to start.';
          parts.push(paragraph('empty', `${what} Status: `, el('b', undefined, status), '. This page updates by itself.'));
        } else parts.push(paragraph('empty', 'Status: ', el('b', undefined, status), '. This screen only shows the intake steps.'));

        detailBox.hidden = false;
        detailBox.replaceChildren(...parts);
        if (withChart && chartCanvas) chartInst = streamChart(s, chartCanvas, wired);
        else chartCanvas = null;
        for (const b of detailBox.querySelectorAll<HTMLButtonElement>('button[data-listen]')) b.addEventListener('click', () => toggleListen(vod, b, wired));
        for (const tr of detailBox.querySelectorAll<HTMLElement>('tr[data-cand]')) {
          tr.addEventListener('click', (e) => void (!(e.target as HTMLElement).closest('button, a') && selectCandidate(tr.dataset.cand ?? '')));
        }
        selectCandidate(cand ?? '');
      }

      /** Nodes and plain text in one paragraph. */
      function paragraph(cls: string | undefined, ...items: (Node | string)[]): HTMLElement {
        const p = el('p', cls);
        p.append(...items);
        return p;
      }

      function actionButton(label: string, cls: string, onClick: () => void): HTMLButtonElement {
        const b = button(label, onClick);
        if (cls) b.className = cls;
        return b;
      }

      // ---- tables
      function table(id: string, headers: string[], cls = ''): { wrap: HTMLElement; table: HTMLTableElement } {
        const t = el('table', `table ${cls}`.trim());
        t.id = id;
        const tr = el('tr');
        for (const h of headers) tr.append(el('th', undefined, h));
        t.append(tr);
        const wrap = el('div', 'scroll');
        wrap.append(t);
        return { wrap, table: t };
      }

      function td(content: Node | string = '', cls?: string): HTMLTableCellElement {
        const c = el('td', cls);
        c.append(content);
        return c;
      }

      function watchCell(vod: string, id: string, start: number | null, listen: boolean): HTMLTableCellElement {
        const c = el('td', 'actions nowrap');
        if (start === null) return c;
        if (listen) {
          const b = el('button', 'small', '▶ Listen');
          b.type = 'button';
          b.dataset.listen = id;
          c.append(b, ' ');
        }
        c.append(extLink(twitchAt(vod, start), 'Watch on Twitch'));
        return c;
      }

      function candidatesTable(vod: string, rows: CandidateRow[], listen: boolean): HTMLElement {
        const t = table('stream-cands', ['Time', 'Length', 'Score', 'Strongest signal', 'First words', '']);
        t.table.rows[0]!.cells[2]!.className = 'num';
        for (const k of rows) {
          const tr = el('tr', 'pick');
          tr.dataset.cand = k.id;
          const words = td(k.words || '–', 'words small-text');
          words.title = k.fullText;
          tr.append(td(el('b', undefined, k.time), 'nowrap'), td(k.length, 'nowrap'), td(k.score, 'num'), td(k.signal, 'nowrap'), words, watchCell(vod, k.id, k.start, listen));
          t.table.append(tr);
        }
        return t.wrap;
      }

      const estimateCell = (e: EstimateView | null): HTMLTableCellElement => {
        if (!e) return td('–', 'num');
        const c = el('td', 'nowrap');
        c.title = e.why;
        c.append(el('b', undefined, e.band), ' ', el('span', 'muted small-text', e.vs));
        return c;
      };

      function momentsTable(vod: string, rows: MomentRow[], listen: boolean): HTMLElement {
        const t = table('stream-cands', ['Time', 'Span → clip', 'Type', 'Why', 'TikTok', 'YouTube', 'Transcript', ''], 'moments');
        for (const m of rows) {
          const tr = el('tr', 'pick');
          tr.dataset.cand = m.id;
          const why = td(m.reason, 'reason small-text');
          if (m.hook) why.append(el('div', 'muted', `“${m.hook}”`));
          const words = el('td', 'words small-text');
          if (m.text) {
            const d = el('details');
            d.append(el('summary', undefined, 'transcript'), m.text);
            words.append(d);
          } else words.append('–');
          tr.append(td(el('b', undefined, m.time), 'nowrap'), td(m.span, 'nowrap'), td(m.type, 'nowrap'), why, estimateCell(m.tiktok), estimateCell(m.youtube), words, watchCell(vod, m.id, m.start, listen));
          t.table.append(tr);
        }
        return t.wrap;
      }

      function skippedList(vod: string, skipped: MomentRow[]): HTMLElement {
        const d = el('details');
        d.append(el('summary', undefined, `Claude skipped ${skipped.length} moment${skipped.length === 1 ? '' : 's'}`));
        const ul = el('ul', 'list');
        for (const m of skipped) {
          const li = el('li');
          const name = el('span', 'name small-text');
          if (m.start !== null) name.append(extLink(twitchAt(vod, m.start), m.time, ''));
          else name.append(m.id);
          name.append(` · ${m.type}: ${m.reason}`);
          li.append(name);
          ul.append(li);
        }
        d.append(ul);
        return d;
      }

      // ---- fetch: the picks are final from here on, a read-only list with each clip's state
      function fetchBody(s: Obj): Node[] {
        const v = fetchView(s);
        const vod = str(s.vod);
        const out: Node[] = [];
        const intro = el('p', 'empty');
        if (v.intro === 'running') intro.append('Fetching the picked moments from Twitch. This page updates by itself.');
        else if (v.intro === 'stopped-here') {
          const b = actionButton('Resume', 'primary', () => void fetchStream(vod, b));
          intro.append('Stopped (PC off or crashed?) ', el('span', 'muted', 'Resume continues with the moments not downloaded yet.'), ' ', b);
        } else if (v.intro === 'stopped-elsewhere') intro.append('Being fetched on ', el('b', undefined, str(s.processor)), ', or stopped there. Resume it on that PC.');
        else intro.append(v.intro === 'editing' ? 'Fetched. Claude writes the edits next.' : v.intro === 'previews' ? 'Previews are ready.' : 'All done.');
        out.push(intro);
        const t = table('stream-fetched', ['Time', 'State', 'Why', '']);
        for (const r of v.rows) {
          const tr = el('tr');
          tr.dataset.cand = r.id;
          const why = el('td', 'reason small-text', r.reason);
          if (r.output) {
            const o = el('div', 'muted', '→ ');
            o.append(el('code', undefined, r.output));
            why.append(o);
          }
          if (r.soundTip) why.append(el('div', 'sound-tip', `Trending sound tip: ${r.soundTip} (text only: add it in the app)`));
          const actions = el('td', 'actions nowrap');
          if (r.canDrop) {
            const drop = el('button', 'small danger', 'Drop');
            drop.type = 'button';
            drop.addEventListener('click', () => void dropMoment(vod, r.id, drop));
            actions.append(drop);
          }
          const stateCell = el('td', 'nowrap');
          stateCell.append(chipNode(`${r.label}${r.rendering ? '…' : ''}`, r.cls, r.state));
          tr.append(td(el('b', undefined, r.time), 'nowrap'), stateCell, why, actions);
          t.table.append(tr);
        }
        out.push(t.wrap);
        if (v.inReview) {
          const p = el('p', 'muted small-text', 'The previews wait in ');
          p.append(button('Review', () => goTo('review')), '.');
          out.push(p);
        }
        if (v.canRetry) {
          const b = actionButton('Retry', 'primary', () => void fetchStream(vod, b));
          out.push(paragraph(undefined, b, ' ', el('span', 'muted small-text', 'Downloads the moments that failed.')));
        }
        return out;
      }

      async function dropMoment(vod: string, id: string, btn: HTMLButtonElement): Promise<void> {
        if (guard.keys.has(`drop/${vod}/${id}`)) return;
        if (!(await fb.confirm([el('p', undefined, 'Drop this moment? Its download failed, so it is not made into a video.')], 'Drop'))) return;
        await guarded(`drop/${vod}/${id}`, btn, async () => {
          try {
            await clip.post(`/api/streams/${enc(vod)}/clips/${enc(id)}/reject`, { reason: '' });
            toast('Dropped');
          } catch (e) {
            toast(e instanceof Error ? e.message : String(e), true);
          }
          detailSig = listSig = '';
          await refresh();
        });
      }

      // ---- listen, select, chart
      function toggleListen(vod: string, b: HTMLButtonElement, cands: { id: string; start: number; end: number }[]): void {
        const row = b.closest('tr')!;
        const table = row.closest('table')!;
        const open = table.querySelector('tr.player-row');
        const same = !!open && open.previousElementSibling === row;
        open?.remove();
        selectCandidate(row.dataset.cand ?? '');
        if (same) return;
        const k = cands.find((c) => c.id === row.dataset.cand);
        if (!k) return;
        const player = el('tr', 'player-row');
        const cell = el('td');
        cell.colSpan = row.children.length;
        const audio = el('audio');
        audio.controls = true;
        audio.autoplay = true;
        audio.src = `${clipMediaUrl('audio', vod)}#t=${Math.floor(k.start)},${Math.ceil(k.end)}`;
        cell.append(audio, ' ', el('span', 'muted small-text', `${hms(k.start)} to ${hms(k.end)}`));
        player.append(cell);
        row.after(player);
      }

      function selectCandidate(id: string, scroll = false): void {
        cand = id || null;
        const rows = [...detailBox.querySelectorAll<HTMLElement>('#stream-cands tr[data-cand]')];
        for (const r of rows) r.classList.toggle('sel', r.dataset.cand === id);
        chartInst?.update('none');
        if (scroll) rows.find((r) => r.dataset.cand === id)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      }

      function streamChart(s: Obj, canvas: HTMLCanvasElement, cands: { id: string; start: number; end: number }[]): ChartInstance | null {
        const curve = (Array.isArray(s.curve) ? s.curve : []).map(Number);
        const end = Math.max(Number(s.duration) || 0, curve.length * 10, ...cands.map((k) => k.end));
        const step = [60, 300, 600, 900, 1800, 3600, 7200].find((n) => end / n <= 10) ?? 7200;
        type Ctx = { ctx: CanvasRenderingContext2D; chartArea?: { left: number; right: number; top: number; bottom: number }; scales: { x: { getPixelForValue(v: number): number } } };
        const spans = {
          id: 'spans',
          beforeDatasetsDraw(c: Ctx) {
            const { ctx, chartArea: a, scales } = c;
            if (!a) return;
            ctx.save();
            for (const k of cands) {
              const l = Math.max(scales.x.getPixelForValue(k.start), a.left);
              const r = Math.min(scales.x.getPixelForValue(k.end), a.right);
              ctx.fillStyle = k.id === cand ? 'rgba(124, 140, 255, 0.5)' : 'rgba(139, 145, 163, 0.25)';
              ctx.fillRect(l, a.top, Math.max(r - l, 2), a.bottom - a.top);
            }
            ctx.restore();
          },
        };
        const accent = token('--accent') || '#7c8cff';
        return chart(canvas, {
          type: 'line',
          data: { datasets: [{ label: 'activity', data: curve.map((y, i) => ({ x: i * 10, y })), borderColor: accent, backgroundColor: accent, borderWidth: 1.5, pointRadius: 0, tension: 0.1 }] },
          plugins: [spans],
          options: {
            scales: {
              x: { type: 'linear', min: 0, max: end, ticks: { stepSize: step, callback: (v: number) => hms(v) }, title: { display: true, text: 'time in the stream' } },
              y: { beginAtZero: true, title: { display: true, text: 'activity' } },
            },
            plugins: {
              legend: { display: false },
              tooltip: { callbacks: { title: (items: { parsed: { x: number } }[]) => hms(items[0]!.parsed.x), label: (c: { parsed: { y: number } }) => `activity ${Number(c.parsed.y).toFixed(1)}` } },
            },
            onClick: (evt: { x: number }, _: unknown, c: ChartInstance) => {
              const t = c.scales.x!.getValueForPixel(evt.x) ?? -1;
              const hit = cands.find((k) => t >= k.start && t <= k.end);
              if (hit) selectCandidate(hit.id, true);
            },
          },
        });
      }

      // ---------------------------------------------------------- render and poll
      function render(): void {
        const msg = engineMsg() ?? loadError;
        message.hidden = !msg;
        message.textContent = msg ?? '';
        body.hidden = !!msg;
        if (msg) return;
        renderControls();
        renderList();
      }

      const loadClaude = (): Promise<boolean | null> =>
        clip
          .get<{ active?: boolean }>('/api/claude')
          .then((r) => !!r?.active)
          .catch(() => null); // no answer: not "waiting for Claude"-certain, the row says what it can

      function schedule(error = false): void {
        clearTimeout(timer);
        const d = pollDelay(streams, shown, { kick: kickActive(), rendering }) ?? (error && shown ? STREAM_POLL_MS : null);
        timer = d === null ? undefined : setTimeout(() => void refresh(), d);
      }

      async function refresh(): Promise<void> {
        clearTimeout(timer);
        timer = undefined;
        if (!shown) return;
        if (engineMsg()) return render(); // the engine is down: no request, no spinner
        const mine = ++seq;
        const rowsMine = ++rowsSeq;
        try {
          const [list, rows, c] = await Promise.all([clip.get<unknown>('/api/streams'), clip.get<unknown>('/api/activity'), loadClaude()]);
          if (mine !== seq) return; // a newer refresh (or hide) came meanwhile
          streams = streamList(list);
          if (rowsMine === rowsSeq) {
            rawRows = rows;
            claude = c;
          }
          if (loadError || settings === null) void loadSettings(); // the engine answers again: the settings may have failed before
          loadError = null;
        } catch (e) {
          if (mine !== seq) return;
          loadError = failText('Could not load the activity', e);
          listSig = '';
          render();
          return schedule(true);
        }
        if (!streams.some((s) => s.vod === sel)) {
          sel = streams[0]?.vod ?? null;
          detailSig = '';
        }
        render();
        await loadDetail(mine);
        if (mine === seq) schedule();
      }

      /** The rows and the Claude line alone (like the old sidebar poll): new rows show without a stream poll. */
      async function refreshRows(): Promise<void> {
        if (!shown || engineMsg() || loadError) return;
        const mine = ++rowsSeq;
        try {
          const [rows, c] = await Promise.all([clip.get<unknown>('/api/activity'), loadClaude()]);
          if (mine !== rowsSeq || !shown) return;
          rawRows = rows;
          claude = c;
          renderList();
        } catch {
          // the full poll reports a failure
        }
      }

      const onEngines = (list: EngineStatusLike[]): void => {
        engines = list;
        enginesKnown = true;
        loadError = null;
        render();
        if (shown) {
          void loadSettings();
          void refresh(); // the engine came or went: look now
        }
      };
      if (streamApp) {
        void streamApp.enginesStatus().then(onEngines).catch(() => {});
        streamApp.onEnginesStatus(onEngines);
      }

      return {
        show() {
          shown = true;
          detailSig = listSig = '';
          void loadSettings();
          void refresh();
          rowsTimer = setInterval(() => void refreshRows(), STREAM_POLL_MS);
        },
        hide() {
          shown = false;
          clearTimeout(timer);
          timer = undefined;
          if (rowsTimer) clearInterval(rowsTimer);
          rowsTimer = undefined;
          seq++; // drop an answer still on its way
          rowsSeq++;
          clearChart();
        },
      };
    },
  };
}
