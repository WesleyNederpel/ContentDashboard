import { clipMediaUrl } from '../api.ts';
import { chart, destroyChart, token } from '../charts.ts';
import { button, el, externalLink } from '../dom.ts';
import { markdownNodes } from '../markdown.ts';
import { safeUrl } from '../url.ts';
import { obj, str, type Obj } from './activity-model.ts';
import { fmt, growthSeries, latestByPost, NAMES, PLATFORMS, videoStats, videoStatus, type Series, type StatsData } from './videos-model.ts';

export type DetailHooks = {
  /** The screen's hooks guard themselves (one createPendingGuard for the whole screen); the detail only calls them. */
  close(): void;
  hide(): Promise<void> | void;
  unlink(platform: string): Promise<void> | void;
};

export type Detail = {
  node: HTMLElement;
  /** Call once the node is in the page: the chart needs its parent's size. */
  draw(): void;
  /** The poll's newer numbers: the table and the chart follow; the player is left alone. */
  update(stats: StatsData): void;
  /** Buttons disabled while the screen's guard holds a request of this video. */
  setBusy(busy: boolean): void;
  dispose(): void;
};

const seriesColor = (p: string): string => token(p === 'tiktok' ? '--accent' : p === 'instagram' ? '--text-muted' : '--text');

/** The Chart.js line chart of views against hours since posted (the Stats screen draws the same one). */
export function growthChartConfig(series: Series[]): { type: string; data: unknown; options: Record<string, unknown> } {
  return {
    type: 'line',
    data: {
      datasets: series.map((s) => ({ label: NAMES[s.platform], data: s.points, borderColor: seriesColor(s.platform), backgroundColor: seriesColor(s.platform), pointRadius: 2, tension: 0.2 })),
    },
    options: {
      scales: { x: { type: 'linear', min: 0, title: { display: true, text: 'hours since posted' } }, y: { beginAtZero: true, title: { display: true, text: 'views' } } },
      plugins: { legend: { display: series.length > 0 }, title: { display: !series.length, text: 'No snapshots for this video yet' } },
    },
  };
}

/** The detail of one video: player, numbers per platform, growth chart, log note and plan. `v` is `GET /api/videos/<name>`. */
export function videoDetail(v: Obj, initial: StatsData, hooks: DetailHooks): Detail {
  let stats = initial;
  let busy = false;
  const name = str(v.name);
  const root = el('div', 'video-detail');
  const make = (label: string, fn: () => unknown): HTMLButtonElement => {
    const b = button(label, () => void fn());
    b.disabled = busy;
    return b;
  };

  const toolbar = el('div', 'toolbar');
  const actions = el('span', 'actions');
  actions.append(make('Remove from list', hooks.hide), make('Close', hooks.close));
  toolbar.append(el('h2', undefined, name), actions);

  const body = el('div', 'detail');
  const output = str(v.output);
  if (v.output_exists && output) {
    const video = el('video');
    video.controls = true;
    video.preload = 'metadata';
    video.src = clipMediaUrl('media', 'output', output.replace(/^output\//, ''));
    body.append(video);
  } else body.append(el('p', 'muted', 'Output file not on this PC (anymore).'));

  const info = el('div', 'info');
  const f = obj(v.features);
  const duration = typeof v.duration === 'number' && v.duration ? `${v.duration.toFixed(1)} s` : '–';
  const head = el('p');
  const bold = (t: string): HTMLElement => el('b', undefined, t);
  head.append(bold('Hook:'), ` ${str(v.hook).replace(/\*/g, '') || '–'} · `, bold('Length:'), ` ${duration} · `, bold('Status:'), ` ${videoStatus({ name, status: str(v.status) }, stats.links)}`);
  info.append(
    head,
    el('p', 'muted', v.features ? `${f.segments} segments · ${f.sfx} SFX · ${f.zooms} zooms · tease ${f.tease ? 'yes' : 'no'} · flashback ${f.flashback ? 'yes' : 'no'}` : 'No plan in this note.'),
  );

  const table = el('table', 'table');
  const fillTable = (): void => {
    table.replaceChildren();
    const head2 = el('tr');
    for (const [t, cls] of [['Platform', ''], ['Views', 'num'], ['Likes', 'num'], ['Comments', 'num'], ['Shares', 'num'], ['Updated', '']] as const) head2.append(el('th', cls, t));
    table.append(head2);
    const vs = videoStats(name, stats.links, latestByPost(stats.rows));
    for (const p of PLATFORMS) {
      const r = vs[p];
      const tr = el('tr');
      const first = el('td', undefined, NAMES[p]);
      if (!r) {
        tr.append(first, Object.assign(el('td', 'muted', 'not linked'), { colSpan: 5 }));
      } else {
        if (safeUrl(r.url)) first.append(' ', externalLink('open', r.url));
        if (obj(obj(stats.links[name])[p]).auto) first.append(' ', el('span', 'muted', 'linked automatically'), ' ', make('Unlink', () => hooks.unlink(p)));
        tr.append(
          first,
          el('td', 'num', fmt(r.views as number | null)),
          el('td', 'num', fmt(r.likes as number | null)),
          el('td', 'num', fmt(r.comments as number | null)),
          el('td', 'num', fmt(r.shares as number | null)),
          el('td', 'muted', str(r.fetched_at).slice(0, 16).replace('T', ' ')),
        );
      }
      table.append(tr);
    }
  };
  fillTable();
  info.append(table);

  const canvasBox = el('div', 'chart');
  canvasBox.style.height = '220px';
  canvasBox.style.marginTop = '12px';
  const canvas = el('canvas');
  canvasBox.append(canvas);
  info.append(canvasBox);

  const note = el('details');
  const noteBody = el('div', 'note');
  noteBody.append(...markdownNodes(str(v.note)));
  note.append(el('summary', undefined, 'Log note'), noteBody);
  const plan = el('details');
  plan.append(el('summary', undefined, 'Plan JSON'), el('pre', 'output', JSON.stringify(v.plan ?? null, null, 2)));
  info.append(note, plan);

  body.append(info);
  root.append(toolbar, body);

  const draw = (): void => {
    chart(canvas, growthChartConfig(growthSeries(stats, name)));
  };

  return {
    node: root,
    draw,
    update(next) {
      stats = next;
      fillTable();
      draw();
    },
    setBusy(b) {
      busy = b;
      for (const x of root.querySelectorAll('button')) x.disabled = b;
    },
    dispose() {
      destroyChart(canvas);
      for (const vid of root.querySelectorAll('video')) {
        vid.pause();
        vid.removeAttribute('src');
        vid.load();
      }
    },
  };
}
