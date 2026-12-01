import { clip, EngineError } from '../api.ts';
import { chart, destroyChart, token } from '../charts.ts';
import { button, el, externalLink } from '../dom.ts';
import type { EngineStatusLike } from '../engine-labels.ts';
import { createFeedback } from '../feedback.ts';
import type { ScreenDef } from '../router.ts';
import { streamApp } from '../streamapp.ts';
import { arr, obj, str, type Obj } from './activity-model.ts';
import { createPendingGuard, reviewEngineMessage } from './review-model.ts';
import { growthChartConfig } from './videos-detail.ts';
import { fmt, growthSeries, latestByPost, PLATFORMS, SHORT, statsData, type StatsData } from './videos-model.ts';
import {
  choiceAverages,
  CSV_FIELDS,
  csvBody,
  csvHeaders,
  ignoreBody,
  JOB_POLL_MS,
  jobDone,
  learningChips,
  linkBody,
  manualBody,
  platformTiles,
  rankVideos,
  reconnectNotes,
  refreshLabel,
  scatterPoints,
  STATS_POLL_MS,
  unlinkedRows,
  type UnlinkedRow,
} from './stats-model.ts';

const errText = (e: unknown): string => (e instanceof Error ? e.message : String(e));
const down = (e: unknown): boolean => e instanceof EngineError && e.status === 0;
const CSV_KEY = 'csv-mapping'; // the old dashboard's key: a saved column mapping carries over

function readMapping(): Record<string, string> {
  try {
    return obj(JSON.parse(localStorage.getItem(CSV_KEY) ?? '{}')) as Record<string, string>;
  } catch {
    return {}; // private window or a broken value
  }
}

const canvasBox = (height?: number): { box: HTMLElement; canvas: HTMLCanvasElement } => {
  const box = el('div', 'chart');
  if (height) box.style.height = `${height}px`;
  const canvas = el('canvas');
  box.append(canvas);
  return { box, canvas };
};

/** Stats: totals per platform, top videos, charts, linking posts to videos, manual numbers and CSV import. */
export const statsScreen: ScreenDef = {
  id: 'stats',
  title: 'Stats',
  mount(root) {
    root.append(el('h1', undefined, 'Stats'));
    const message = el('p', 'videos-message');
    message.hidden = true;
    const main = el('div', 'videos-screen stats-screen');
    const feedback = createFeedback();
    const { toast } = feedback;
    root.append(message, main, ...feedback.nodes);

    // ------------------------------------------------------------ layout
    const box = (): HTMLElement => el('section', 'videos-box');
    const head = box();
    const refreshBtn = button('Refresh stats', () => void runRefresh());
    const refreshState = el('span', 'muted small-text');
    const headBar = el('div', 'toolbar');
    headBar.append(el('h2', undefined, 'Stats'), refreshState, refreshBtn);
    const notes = el('div', 'errors small-text');
    const learning = el('div', 'chips');
    head.append(headBar, notes, learning);
    const tiles = el('div', 'tiles');

    const topBox = box();
    topBox.append(el('h2', undefined, 'Top videos'));
    const topTable = el('table', 'table');
    topBox.append(topTable);

    const growthBox = box();
    const growthBar = el('div', 'toolbar');
    const growthSelect = el('select');
    growthSelect.setAttribute('aria-label', 'Video for the views chart');
    growthBar.append(el('h2', undefined, 'Views over time'), growthSelect);
    const growth = canvasBox();
    growthBox.append(growthBar, growth.box, el('p', 'muted small-text', 'Hours since each post went up (first 2 days). Snapshots are taken every hour.'));
    const cols = el('div', 'stats-cols');
    cols.append(topBox, growthBox);

    const choicesBox = box();
    const scatter = canvasBox();
    const choice = canvasBox();
    const scatterCol = el('div');
    scatterCol.append(el('h3', undefined, 'Length vs. views'), scatter.box);
    const choiceCol = el('div');
    choiceCol.append(el('h3', undefined, 'Average views per choice'), choice.box);
    const choiceCols = el('div', 'stats-cols');
    choiceCols.append(scatterCol, choiceCol);
    choicesBox.append(el('h2', undefined, 'Edit choices vs. views'), choiceCols);

    const unlinkedBox = box();
    const unlinkedNote = el('p', 'errors');
    unlinkedNote.hidden = true;
    const unlinkedTable = el('table', 'table');
    unlinkedBox.append(el('h2', undefined, 'Unlinked posts'), el('p', 'muted small-text', "Posts the platforms gave us that aren't tied to a video yet."), unlinkedNote, unlinkedTable);

    // ------------------------------------------------------------ manual numbers and CSV import (forms are built once)
    const labelled = (text: string, control: HTMLElement): HTMLLabelElement => {
      const l = el('label', 'field', text);
      l.append(control);
      return l;
    };
    const platformSelect = (): HTMLSelectElement => {
      const s = el('select');
      s.name = 'platform';
      for (const p of PLATFORMS) s.append(Object.assign(el('option', undefined, p), { value: p }));
      return s;
    };
    const input = (name: string, type = 'text'): HTMLInputElement => Object.assign(el('input'), { name, type });

    const manualBox = box();
    const manualForm = el('form', 'stats-form');
    const m = { platform: platformSelect(), url: input('url'), views: input('views'), likes: input('likes'), comments: input('comments'), shares: input('shares'), posted_at: input('posted_at', 'date') };
    m.url.required = true;
    m.url.placeholder = 'https://…';
    for (const k of ['views', 'likes', 'comments', 'shares'] as const) m[k].inputMode = 'numeric';
    const manualSave = Object.assign(el('button', 'primary', 'Save numbers'), { type: 'submit' });
    manualForm.append(
      labelled('Platform', m.platform), labelled('Post link', m.url), labelled('Views', m.views), labelled('Likes', m.likes),
      labelled('Comments', m.comments), labelled('Shares', m.shares), labelled('Posted on', m.posted_at), manualSave,
    );
    manualBox.append(el('h2', undefined, 'Manual numbers'), manualForm);

    const csvBox = box();
    const csvForm = el('form', 'stats-form');
    const csvPlatform = platformSelect();
    const csvFile = Object.assign(el('input'), { type: 'file', accept: '.csv,text/csv' });
    const csvMapping = el('div', 'stats-form');
    const csvImport = Object.assign(el('button', 'primary', 'Import'), { type: 'submit', disabled: true });
    csvForm.append(labelled('Platform', csvPlatform), labelled('CSV file', csvFile), csvMapping, csvImport);
    csvBox.append(el('h2', undefined, 'CSV import'), csvForm);
    const formCols = el('div', 'stats-cols');
    formCols.append(manualBox, csvBox);

    main.append(head, tiles, cols, choicesBox, unlinkedBox, formCols);

    // ------------------------------------------------------------ state
    const guard = createPendingGuard();
    let engines: EngineStatusLike[] = [];
    let enginesKnown = false;
    let shown = false;
    let timer: ReturnType<typeof setInterval> | undefined;
    let seq = 0;
    let jobToken = 0;
    let pollError: string | null = null;

    let stats: StatsData = { rows: [], links: {} };
    let learningData: unknown = null;
    let refreshData: unknown = null;
    let videos: Obj[] = [];
    let unlinked: UnlinkedRow[] = [];
    let errors: { stats: string | null; videos: string | null; unlinked: string | null } = { stats: null, videos: null, unlinked: null };
    let csvText: string | null = null;
    const picks = new Map<string, string>(); // the video chosen per unlinked post, kept across a reload
    let unlinkedSig = '';

    const engineMsg = (): string | null => (enginesKnown ? reviewEngineMessage(engines) : null);

    // ------------------------------------------------------------ render
    function renderHead(): void {
      refreshBtn.disabled = guard.keys.has('refresh');
      refreshBtn.textContent = guard.keys.has('refresh') ? 'Refreshing…' : 'Refresh stats';
      refreshState.textContent = guard.keys.has('refresh') ? 'refreshing…' : refreshLabel(obj(refreshData));
      const lines = [...reconnectNotes(obj(refreshData))];
      for (const [what, e] of [['Stats', errors.stats], ['Videos', errors.videos]] as const) if (e) lines.push(`${what}: ${e}`);
      notes.replaceChildren(...lines.map((l) => el('div', undefined, l)));
      learning.replaceChildren(...learningChips(learningData).map((c) => el('span', `chip${c.late ? ' bad' : ''}`, c.text)));
    }

    function renderTiles(latest: Map<string, Obj>): void {
      tiles.replaceChildren(
        ...platformTiles(latest, stats.links).map((t) => {
          const tile = el('div', `tile ${t.platform}`);
          tile.append(el('div', 'label muted', t.label), el('div', 'value', fmt(t.views)), el('div', 'sub muted small-text', `views · ${fmt(t.likes)} likes · ${t.posts} posts`));
          return tile;
        }),
      );
    }

    const cell = (text: string, cls?: string): HTMLTableCellElement => el('td', cls, text);

    function render(): void {
      const msg = engineMsg() ?? pollError;
      message.hidden = !msg;
      message.textContent = msg ?? '';
      main.hidden = !!msg;
      if (msg || !shown) return; // a chart on a hidden screen has no size
      const latest = latestByPost(stats.rows);
      const ranked = rankVideos(videos, latest, stats.links);
      renderHead();
      renderTiles(latest);

      const header = el('tr');
      header.append(el('th', undefined, 'Video'), ...PLATFORMS.map((p) => el('th', 'num', SHORT[p])), el('th', 'num', 'Total'));
      const body = ranked.slice(0, 10).map((o) => {
        const tr = el('tr');
        tr.append(cell(o.name), ...PLATFORMS.map((p) => cell(fmt(o.vs[p]?.views as number | null | undefined), 'num')));
        const total = cell('', 'num');
        total.append(el('b', undefined, fmt(o.total)));
        tr.append(total);
        return tr;
      });
      const empty = el('tr');
      const emptyCell = el('td', 'muted', 'No linked posts yet. Connect a platform in Settings, then link posts below.');
      emptyCell.colSpan = 5;
      empty.append(emptyCell);
      topTable.replaceChildren(header, ...(body.length ? body : [empty]));

      const keep = growthSelect.value;
      growthSelect.replaceChildren(
        ...(ranked.length ? ranked.map((o) => Object.assign(el('option', undefined, o.name), { value: o.name })) : [Object.assign(el('option', undefined, '(no linked videos)'), { value: '' })]),
      );
      if (keep && ranked.some((o) => o.name === keep)) growthSelect.value = keep;
      drawGrowth();

      chart(scatter.canvas, {
        type: 'scatter',
        data: { datasets: [{ label: 'videos', data: scatterPoints(ranked), backgroundColor: token('--accent'), pointRadius: 5 }] },
        options: {
          plugins: {
            legend: { display: false },
            tooltip: { callbacks: { label: (c: { raw: { name: string; x: number | null; y: number } }) => `${c.raw.name}: ${fmt(c.raw.y)} views, ${c.raw.x?.toFixed(1)} s` } },
          },
          scales: { x: { title: { display: true, text: 'length (s)' } }, y: { beginAtZero: true, title: { display: true, text: 'total views' } } },
        },
      });
      const avg = choiceAverages(ranked);
      chart(choice.canvas, {
        type: 'bar',
        data: { labels: avg.map((a) => a.label), datasets: [{ data: avg.map((a) => a.value), backgroundColor: token('--accent') }] },
        options: { indexAxis: 'y', plugins: { legend: { display: false } }, scales: { x: { beginAtZero: true, title: { display: true, text: 'average views' } } } },
      });
      renderUnlinked();
    }

    function drawGrowth(): void {
      chart(growth.canvas, growthChartConfig(growthSeries(stats, growthSelect.value, 48)));
    }
    growthSelect.addEventListener('change', drawGrowth);

    function renderUnlinked(force = false): void {
      const sig = JSON.stringify([unlinked, videos.map((v) => v.name), errors.unlinked, [...guard.keys].filter((k) => k.startsWith('row:'))]);
      if (!force && sig === unlinkedSig) return;
      unlinkedSig = sig;
      unlinkedNote.hidden = !errors.unlinked;
      unlinkedNote.textContent = errors.unlinked ? `Unlinked posts: ${errors.unlinked}` : '';
      unlinkedTable.hidden = !!errors.unlinked;
      if (errors.unlinked) return;
      const header = el('tr');
      header.append(el('th', undefined, 'Post'), el('th', undefined, 'Posted'), el('th', 'num', 'Views'), el('th', undefined, 'Video'), el('th'));
      const rows = unlinked.map((r) => {
        const tr = el('tr');
        const post = cell(`${SHORT[r.platform] ?? r.platform} `);
        post.append(externalLink(r.label, r.url));
        const select = el('select');
        select.setAttribute('aria-label', `Video for ${r.label}`);
        select.append(Object.assign(el('option', undefined, '— pick —'), { value: '' }));
        for (const v of videos) select.append(Object.assign(el('option', undefined, str(v.name)), { value: str(v.name) }));
        select.value = picks.get(r.key) ?? r.suggestion?.video ?? '';
        select.addEventListener('change', () => picks.set(r.key, select.value));
        const pick = cell('');
        pick.append(select);
        if (r.suggestion) pick.append(' ', el('span', 'muted small-text', `suggested (${r.suggestion.percent}%)`));
        const busy = guard.keys.has(`row:${r.key}`);
        const link = button('Link', () => void linkPost(r, select));
        const ignore = button('Not a clip', () => void ignorePost(r));
        link.disabled = ignore.disabled = busy;
        const actions = cell('', 'actions');
        actions.append(link, ' ', ignore);
        tr.append(post, cell(r.posted), cell(fmt(r.views), 'num'), pick, actions);
        return tr;
      });
      const empty = el('tr');
      const emptyCell = el('td', 'muted', 'Nothing to link.');
      emptyCell.colSpan = 5;
      empty.append(emptyCell);
      unlinkedTable.replaceChildren(header, ...(rows.length ? rows : [empty]));
    }

    // ------------------------------------------------------------ load
    async function refresh(): Promise<void> {
      if (!shown) return;
      if (engineMsg()) return render(); // the engine is down: no request, no spinner
      const mine = ++seq;
      const [s, v, u, st] = await Promise.allSettled([
        clip.get<unknown>('/api/stats'),
        clip.get<unknown>('/api/videos?all=1'),
        clip.get<unknown>('/api/unlinked'),
        clip.get<unknown>('/api/settings'),
      ]);
      if (mine !== seq || !shown) return; // a newer load started, or the screen left
      const failures = [s, v, u, st].filter((r): r is PromiseRejectedResult => r.status === 'rejected');
      if (failures.length === 4 && failures.every((f) => down(f.reason))) {
        pollError = 'The clip engine is not running.';
        return render();
      }
      pollError = null;
      errors = {
        stats: s.status === 'rejected' ? errText(s.reason) : null,
        videos: v.status === 'rejected' ? errText(v.reason) : null,
        unlinked: u.status === 'rejected' ? errText(u.reason) : null,
      };
      if (s.status === 'fulfilled') {
        stats = statsData(s.value);
        learningData = obj(s.value).learning;
      }
      if (v.status === 'fulfilled') videos = arr(v.value).filter((x) => typeof x.name === 'string' && x.name);
      if (u.status === 'fulfilled') unlinked = unlinkedRows(u.value);
      if (st.status === 'fulfilled') refreshData = obj(st.value).refresh;
      render();
    }

    // ------------------------------------------------------------ actions
    /** Runs one request under its guard key; a second click on the same thing while it is on its way does nothing. */
    async function run(key: string, fn: () => Promise<void>, after: 'render' | 'head' = 'render'): Promise<void> {
      if (!guard.begin(key)) return;
      if (after === 'render') renderUnlinked();
      else renderHead();
      try {
        await fn();
      } catch (e) {
        toast(errText(e), true);
      } finally {
        guard.end(key);
      }
      if (shown) await refresh();
      renderUnlinked();
      renderHead();
    }

    const linkPost = (r: UnlinkedRow, select: HTMLSelectElement): Promise<void> => {
      const video = select.value;
      if (!video) {
        toast('Pick a video first', true);
        return Promise.resolve();
      }
      return run(`row:${r.key}`, async () => {
        await clip.post('/api/link', linkBody(video, r));
        picks.delete(r.key);
        toast(`Linked to ${video}`);
      });
    };
    const ignorePost = (r: UnlinkedRow): Promise<void> =>
      run(`row:${r.key}`, async () => {
        await clip.post('/api/ignore', ignoreBody(r));
        picks.delete(r.key);
      });

    const sleep = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));

    /** Refresh: start the job, then ask for it every 2 s until it is done or failed (the IPC proxy does not stream). */
    async function runRefresh(): Promise<void> {
      if (!guard.begin('refresh')) return;
      const mine = jobToken;
      renderHead();
      try {
        const job = obj(await clip.post<unknown>('/api/refresh', {}));
        if (job.id == null) throw new Error('The clip engine did not start a refresh.');
        const path = `/api/jobs/${encodeURIComponent(str(job.id))}`;
        for (;;) {
          await sleep(JOB_POLL_MS);
          if (!shown || mine !== jobToken) return; // the screen left: stop asking (the job goes on in the engine)
          const j = await clip.get<unknown>(path);
          if (!jobDone(j)) continue;
          if (obj(j).state !== 'done') toast('Refreshing the stats failed', true);
          break;
        }
      } catch (e) {
        toast(errText(e), true);
      } finally {
        guard.end('refresh');
        renderHead();
      }
      if (shown && mine === jobToken) await refresh();
    }

    manualForm.addEventListener('submit', (e) => {
      e.preventDefault();
      manualSave.disabled = true;
      void run('manual', async () => {
        await clip.post('/api/manual', manualBody({ platform: m.platform.value, url: m.url.value, views: m.views.value, likes: m.likes.value, comments: m.comments.value, shares: m.shares.value, posted_at: m.posted_at.value }));
        toast('Numbers saved. Link the post to its video under Unlinked posts.');
        manualForm.reset();
      }, 'head').finally(() => {
        manualSave.disabled = false;
      });
    });

    csvFile.addEventListener('change', () => {
      const file = csvFile.files?.[0];
      if (!file) return;
      void file.text().then(
        (text) => {
          const saved = readMapping();
          const headers = csvHeaders(text);
          csvText = text;
          csvMapping.replaceChildren(
            ...CSV_FIELDS.map((f) => {
              const s = el('select');
              s.name = `map-${f}`;
              s.append(Object.assign(el('option', undefined, '(none)'), { value: '' }));
              for (const h of headers) s.append(Object.assign(el('option', undefined, h), { value: h }));
              s.value = headers.includes(saved[f] ?? '') ? saved[f]! : '';
              return labelled(f, s);
            }),
          );
          csvImport.disabled = false;
        },
        (e) => toast(`Could not read the file: ${errText(e)}`, true),
      );
    });
    csvForm.addEventListener('submit', (e) => {
      e.preventDefault();
      if (csvText == null) return;
      const text = csvText;
      const mapping: Record<string, string> = {};
      for (const f of CSV_FIELDS) {
        const s = csvMapping.querySelector<HTMLSelectElement>(`select[name="map-${f}"]`);
        if (s?.value) mapping[f] = s.value;
      }
      try {
        localStorage.setItem(CSV_KEY, JSON.stringify(mapping));
      } catch {
        /* not important */
      }
      csvImport.disabled = true;
      void run('csv', async () => {
        const r = obj(await clip.post<unknown>('/api/csv', csvBody(csvPlatform.value, mapping, text)));
        toast(`${Number(r.rows)} rows imported`);
      }, 'head').finally(() => {
        csvImport.disabled = csvText == null;
      });
    });

    const onEngines = (list: EngineStatusLike[]): void => {
      engines = list;
      enginesKnown = true;
      pollError = null;
      render();
      if (shown) void refresh(); // the engine came or went: reload now
    };

    if (streamApp) {
      void streamApp.enginesStatus().then(onEngines).catch(() => {});
      streamApp.onEnginesStatus(onEngines);
    }

    return {
      show() {
        shown = true;
        render(); // what was loaded before, at once
        void refresh();
        timer = setInterval(() => void refresh(), STATS_POLL_MS);
      },
      hide() {
        shown = false;
        if (timer) clearInterval(timer);
        timer = undefined;
        seq++; // drop an answer still on its way
        jobToken++; // stop asking for a refresh job
        for (const c of [growth.canvas, scatter.canvas, choice.canvas]) destroyChart(c);
      },
    };
  },
};
