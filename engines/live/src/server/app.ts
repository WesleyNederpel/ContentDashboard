import { applyGoals, describeGoals, loadGoals } from '../domain/goals.ts';
import type { StreamDataFrame } from '../domain/stream-data.ts';
import type { StreamDataHub } from './stream-data.ts';
import { createServer, type IncomingMessage, type Server, type ServerResponse } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { extname, resolve, sep } from 'node:path';
import { WebSocketServer, type WebSocket } from 'ws';
import type { ChatHub } from '../chat/hub.ts';
import type { ChatFrame } from '../chat/types.ts';
import type { Config } from '../config.ts';
import type { Store } from '../db/store.ts';
import { buildCredits, selectSnapshotSession } from '../domain/snapshot.ts';
import { summarize } from '../domain/summary.ts';
import type { SessionManager } from '../domain/sessions.ts';
import { loadSettings, validateSettings, type CreditsSettings } from '../domain/settings.ts';
import { createTestSession, demoFollowers } from '../domain/testdata.ts';
import { BodyError, readJson } from './body.ts';
import { PlayCoordinator, type PlayFailure } from './play.ts';
import type { Logger } from '../log.ts';
import type { AppStatus } from '../status.ts';
import type { Follower } from '../domain/types.ts';
import { AuthError, OPTIONAL_SCOPES, type TwitchAuth } from '../twitch/auth.ts';
import type { YouTubeAuth } from '../youtube/auth.ts';
import type { DonoLinkLink } from '../donolink/link.ts';

export interface AppDeps {
  store: Store;
  auth: TwitchAuth;
  status: AppStatus;
  config: Config;
  log: Logger;
  chat: ChatHub;
  sessions: SessionManager;
  now?: () => Date;
  /** How long "Speel af in OBS" waits for an overlay to answer (default 2000 ms). */
  playTimeoutMs?: number;
  /** Called after a successful Twitch login (the app starts EventSub here). */
  onTwitchLogin?: () => void;
  youtubeAuth?: YouTubeAuth;
  /** Follows within a session, fetched when the credits start (default: none). */
  followers?: (since: Date, until: Date | null) => Promise<Follower[]>;
  /** Called after a successful YouTube login (the app starts the live-chat poller here). */
  onYouTubeLogin?: () => void;
  /** DonoLink: key management and the donations refresh run when the credits start. */
  donolink?: {
    link: Pick<DonoLinkLink, 'state' | 'info' | 'saveKey' | 'removeKey'>;
    /** windowStart: start of the session the credits are for (open or just closed). */
    refresh: (windowStart: Date) => Promise<void>;
  };
  /** Live numbers for the /stream overlays. Without it they show chat only. */
  streamData?: Pick<StreamDataHub, 'subTotal' | 'push' | 'subscribe'>;
}

const MIME: Record<string, string> = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
  '.woff2': 'font/woff2',
  '.woff': 'font/woff',
  '.map': 'application/json; charset=utf-8',
};

function errName(e: unknown): string {
  return e instanceof Error ? e.name : 'Error';
}

function escapeHtml(s: string): string {
  return s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!);
}

function send(res: ServerResponse, status: number, type: string, body: string | Buffer, extra: Record<string, string> = {}): void {
  res.writeHead(status, {
    'content-type': type,
    'cache-control': 'no-store',
    'x-content-type-options': 'nosniff',
    ...extra,
  });
  res.end(body);
}

function sendJson(res: ServerResponse, value: unknown): void {
  send(res, 200, 'application/json; charset=utf-8', JSON.stringify(value));
}

function sendStatus(res: ServerResponse, status: number, value: unknown, extra: Record<string, string> = {}): void {
  send(res, status, 'application/json; charset=utf-8', JSON.stringify(value), extra);
}

const PLAY_MESSAGES: Record<PlayFailure, string> = {
  live: 'Er loopt een stream. Testcredits zijn uitgeschakeld.',
  noOverlay: 'De overlay is niet verbonden. Staat de Browser Source Credits in OBS?',
  notActive: 'Zet eerst de scene Ending live in Program.',
  busy: 'De credits spelen al af. Wacht tot ze klaar zijn.',
  streaming:
    'OBS is aan het streamen, of de OBS-status is niet leesbaar. Zet bij de Browser Source Credits "Page permissions" op minstens "Read access to OBS status information".',
  timeout: 'De overlay reageerde niet.',
};

function page(title: string, message: string): string {
  return (
    '<!doctype html><html lang="nl"><head><meta charset="utf-8">' +
    '<meta name="viewport" content="width=device-width, initial-scale=1">' +
    `<title>${escapeHtml(title)}</title>` +
    '<style>body{font-family:system-ui,sans-serif;background:#111;color:#eee;display:grid;place-items:center;min-height:100vh;margin:0}' +
    'main{max-width:32rem;padding:2rem}h1{font-size:1.5rem}</style></head>' +
    `<body><main><h1>${escapeHtml(title)}</h1><p>${escapeHtml(message)}</p></main></body></html>`
  );
}

export function createApp(deps: AppDeps): Server {
  const { store, auth, status, config, log } = deps;
  const now = deps.now ?? (() => new Date());
  const play = new PlayCoordinator({ timeoutMs: deps.playTimeoutMs ?? 2000 });
  const webRoot = resolve(config.webRoot);
  const allowedOrigins = new Set([`http://127.0.0.1:${config.port}`, `http://localhost:${config.port}`]);
  const allowedHosts = new Set(['127.0.0.1', 'localhost']);

  /** Browsers send Origin on cross-site requests; Host guards against DNS rebinding. */
  function allowed(req: IncomingMessage): boolean {
    const origin = req.headers.origin;
    if (origin !== undefined && !allowedOrigins.has(origin)) return false;
    const host = req.headers.host;
    if (host === undefined) return false;
    const name = host.startsWith('[') ? host.slice(0, host.indexOf(']') + 1) : host.split(':')[0]!;
    return allowedHosts.has(name.toLowerCase());
  }

  /** Writes need an Origin from the allowed set (a missing one is not enough) and a good Host. */
  function writeAllowed(req: IncomingMessage): boolean {
    const origin = req.headers.origin;
    return origin !== undefined && allowedOrigins.has(origin) && allowed(req);
  }

  // A login lost after startup (failed refresh) shows up here before the chat reader's next check.
  function youtubeStatus(): AppStatus['youtube'] {
    const state = deps.youtubeAuth?.state;
    return state === 'needs_login' || state === 'not_configured' ? state : status.youtube;
  }

  const fetchFollowers = deps.followers ?? (async () => []);

  async function credits() {
    const at = now();
    const session = selectSnapshotSession(store, at);
    const settings = loadSettings(store);
    const followersOn = settings.sections.some((s) => s.key === 'followers' && s.enabled);
    const donationsOn = settings.sections.some((s) => s.key === 'donations' && s.enabled);
    // Both start together; each side catches its own error so one failing never costs the other.
    const followersPromise: Promise<Follower[]> =
      session && followersOn
        ? fetchFollowers(session.startedAt, session.endedAt).catch((e: unknown) => {
            log.warn('Fetching followers failed', { error: errName(e) });
            return [];
          })
        : Promise.resolve([]);
    const donationsPromise: Promise<void> =
      session && donationsOn && deps.donolink
        ? deps.donolink.refresh(session.startedAt).catch((e: unknown) => {
            log.warn('Refreshing DonoLink donations failed', { error: errName(e) });
          })
        : Promise.resolve();
    const [followers] = await Promise.all([followersPromise, donationsPromise]);
    const payload = buildCredits({
      session,
      chat: session ? store.chatCounts(session.id) : [],
      events: session ? store.events(session.id) : [],
      settings,
      ownLogin: auth.login ?? config.ownLogin,
      now: at,
      followers,
    });
    if (session) store.saveSnapshot(session.id, JSON.stringify(payload), at);
    return payload;
  }

  /** Test payload from the latest test session (created when none exists). Never saved as a snapshot. */
  function testCredits(settings: CreditsSettings) {
    const at = now();
    const session = store.getLatestTestSession() ?? store.getSession(createTestSession(store, at))!;
    return buildCredits({
      session,
      chat: store.chatCounts(session.id),
      events: store.events(session.id),
      settings,
      ownLogin: auth.login ?? config.ownLogin,
      now: at,
      followers: demoFollowers(session.endedAt ?? at),
    });
  }

  async function serveStatic(res: ServerResponse, rawPath: string): Promise<void> {
    let decoded: string;
    try {
      decoded = decodeURIComponent(rawPath);
    } catch {
      return send(res, 404, 'text/plain; charset=utf-8', 'Niet gevonden');
    }
    const relative =
      rawPath === '/overlay' || rawPath === '/overlay/'
        ? 'overlay/index.html'
        : rawPath === '/chat' || rawPath === '/chat/'
          ? 'chat/index.html'
          : rawPath === '/stream' || rawPath === '/stream/'
            ? 'stream/index.html'
          : rawPath === '/paneel' || rawPath === '/paneel/'
            ? 'panel/index.html'
            : decoded;
    const file = resolve(webRoot, '.' + (relative.startsWith('/') ? relative : '/' + relative));
    if (decoded.includes('\0') || !file.startsWith(webRoot + sep)) {
      return send(res, 404, 'text/plain; charset=utf-8', 'Niet gevonden');
    }
    try {
      if (!(await stat(file)).isFile()) throw new Error('not a file');
      const data = await readFile(file);
      send(res, 200, MIME[extname(file).toLowerCase()] ?? 'application/octet-stream', data);
    } catch {
      send(res, 404, 'text/plain; charset=utf-8', 'Niet gevonden');
    }
  }

  /** The goals as the panel shows them; no count yet (Twitch not reached) is null. */
  const goalsNow = () => describeGoals(store, loadGoals(store), deps.streamData?.subTotal ?? null);

  function notAllowed(res: ServerResponse, allow: string): void {
    sendStatus(res, 405, { error: 'Methode niet toegestaan.' }, { allow });
  }

  function donolinkStatus() {
    const link = deps.donolink?.link;
    return { donolink: link?.state ?? 'not_configured', donolinkInfo: link && link.state !== 'not_configured' ? link.info : null };
  }

  /** Settings and session routes. Returns false when the path is not one of them. */
  async function routeApi(req: IncomingMessage, res: ServerResponse, method: string, path: string): Promise<boolean> {
    const isRead = method === 'GET' || method === 'HEAD';
    if (path === '/api/settings') {
      if (isRead) sendJson(res, loadSettings(store));
      else if (method === 'PUT') {
        const result = validateSettings(await readJson(req));
        if (!result.ok) sendStatus(res, 400, { errors: result.errors });
        else {
          store.putSetting('credits', result.settings);
          sendStatus(res, 200, loadSettings(store));
        }
      } else notAllowed(res, 'GET, HEAD, PUT');
      return true;
    }
    if (path === '/api/goals') {
      if (isRead) sendJson(res, goalsNow());
      else if (method === 'PUT') {
        const result = applyGoals(store, await readJson(req), deps.streamData?.subTotal ?? null);
        if (!result.ok) sendStatus(res, 400, { errors: result.errors });
        else {
          deps.streamData?.push();
          sendStatus(res, 200, goalsNow());
        }
      } else notAllowed(res, 'GET, HEAD, PUT');
      return true;
    }
    if (path === '/api/donolink/key') {
      const link = deps.donolink?.link;
      if (method !== 'POST' && method !== 'DELETE') notAllowed(res, 'POST, DELETE');
      else if (!link) sendStatus(res, 404, { error: 'DonoLink is niet beschikbaar.' });
      else if (method === 'POST') {
        const body = await readJson(req);
        const key = typeof body === 'object' && body !== null ? (body as { key?: unknown }).key : undefined;
        if (typeof key !== 'string') sendStatus(res, 400, { error: 'Dit lijkt geen DonoLink-sleutel.' });
        else {
          const result = await link.saveKey(key);
          if (result.ok) sendStatus(res, 200, donolinkStatus());
          else sendStatus(res, result.status, { error: result.error });
        }
      } else {
        await link.removeKey();
        sendStatus(res, 200, donolinkStatus());
      }
      return true;
    }
    if (path === '/api/test/data') {
      if (method !== 'POST') notAllowed(res, 'POST');
      else {
        await readJson(req);
        sendStatus(res, 201, { sessionId: createTestSession(store, now()) });
      }
      return true;
    }
    if (path === '/api/test/play') {
      if (method !== 'POST') {
        notAllowed(res, 'POST');
        return true;
      }
      // no body is read: the request carries nothing
      const result: { ok: true } | { ok: false; reason: PlayFailure } = store.getOpenSession()
        ? { ok: false, reason: 'live' }
        : await play.play();
      if (result.ok) sendStatus(res, 200, { ok: true });
      else sendStatus(res, 409, { ok: false, reason: result.reason, message: PLAY_MESSAGES[result.reason] });
      return true;
    }
    if (path === '/api/preview') {
      if (method !== 'POST') {
        notAllowed(res, 'POST');
        return true;
      }
      const body = await readJson(req);
      const draft = typeof body === 'object' && body !== null ? (body as { settings?: unknown }).settings : undefined;
      let settings = loadSettings(store);
      if (draft !== undefined) {
        const result = validateSettings(draft);
        if (!result.ok) {
          sendStatus(res, 400, { errors: result.errors });
          return true;
        }
        settings = result.settings;
      }
      sendJson(res, testCredits(settings));
      return true;
    }
    if (path === '/api/sessions') {
      if (isRead) sendJson(res, { sessions: store.listSessions(50).map((s) => summarize(store, s)) });
      else if (method === 'POST') {
        const id = deps.sessions.startManual(now());
        sendStatus(res, 201, { session: summarize(store, store.getSession(id)!) });
      } else notAllowed(res, 'GET, HEAD, POST');
      return true;
    }
    const one = /^\/api\/sessions\/(\d+)$/.exec(path);
    if (one) {
      if (!isRead) {
        notAllowed(res, 'GET, HEAD');
        return true;
      }
      const session = store.getSession(Number(one[1]));
      if (!session || session.isTest) sendStatus(res, 404, { error: 'Sessie niet gevonden.' });
      else
        sendJson(res, {
          session: summarize(store, session),
          snapshots: store.snapshots(session.id).map((s) => ({ id: s.id, createdAt: s.createdAt.toISOString() })),
        });
      return true;
    }
    const close = /^\/api\/sessions\/(\d+)\/close$/.exec(path);
    if (close) {
      if (method !== 'POST') {
        notAllowed(res, 'POST');
        return true;
      }
      const id = Number(close[1]);
      const open = store.getOpenSession();
      if (!open || open.id !== id) {
        sendStatus(res, 409, { error: 'Deze sessie is niet open.' });
        return true;
      }
      deps.sessions.closeManual(now());
      sendStatus(res, 200, { session: summarize(store, store.getSession(id)!) });
      return true;
    }
    const snap = /^\/api\/snapshots\/(\d+)$/.exec(path);
    if (snap) {
      if (!isRead) {
        notAllowed(res, 'GET, HEAD');
        return true;
      }
      const row = store.getSnapshot(Number(snap[1]));
      const owner = row ? store.getSession(row.sessionId) : null;
      if (!row || (owner && owner.isTest)) sendStatus(res, 404, { error: 'Momentopname niet gevonden.' });
      else send(res, 200, 'application/json; charset=utf-8', row.json);
      return true;
    }
    return false;
  }

  async function route(req: IncomingMessage, res: ServerResponse): Promise<void> {
    if (!allowed(req)) return send(res, 403, 'text/plain; charset=utf-8', 'Niet toegestaan');
    const method = req.method ?? 'GET';
    const isRead = method === 'GET' || method === 'HEAD';
    if (!isRead && !writeAllowed(req)) return send(res, 403, 'text/plain; charset=utf-8', 'Niet toegestaan');
    const url = req.url ?? '/';
    const q = url.indexOf('?');
    const path = q === -1 ? url : url.slice(0, q);
    const query = new URLSearchParams(q === -1 ? '' : url.slice(q + 1));

    const api = await routeApi(req, res, method, path);
    if (api) return;
    if (!isRead) {
      return send(res, 405, 'text/plain; charset=utf-8', 'Methode niet toegestaan', { allow: 'GET, HEAD' });
    }

    switch (path) {
      case '/api/credits':
        if (query.get('test') === '1') {
          if (store.getOpenSession()) {
            return sendStatus(res, 409, { error: 'Er loopt een stream. Testcredits zijn uitgeschakeld.' });
          }
          return sendJson(res, testCredits(loadSettings(store)));
        }
        return sendJson(res, await credits());
      case '/api/status':
        return sendJson(res, {
          // Auth changes after startup (refresh, hourly validation) must show up here too.
          twitch: auth.starting || auth.state === 'ok' ? status.twitch : auth.state,
          twitchLogin: status.twitchLogin,
          overlayClients: status.overlayClients,
          chatClients: status.chatClients,
          youtube: youtubeStatus(),
          twitchFollowers: auth.hasScope(OPTIONAL_SCOPES[0]),
          ...donolinkStatus(),
          session: ((open) => (open ? summarize(store, open) : null))(store.getOpenSession()),
        });
      case '/auth/twitch': {
        if (auth.starting) {
          return send(
            res,
            503,
            'text/html; charset=utf-8',
            page('Even geduld', 'De app start nog op. Probeer het over een paar seconden opnieuw.'),
            { 'retry-after': '5' },
          );
        }
        if (auth.secretsUnreadable) {
          return send(
            res,
            500,
            'text/html; charset=utf-8',
            page(
              'Twitch-gegevens onleesbaar',
              'De Twitch-gegevens konden niet worden gelezen. Draai `npm run setup:twitch` opnieuw.',
            ),
          );
        }
        try {
          res.writeHead(302, { location: auth.loginUrl(), 'cache-control': 'no-store' });
          return void res.end();
        } catch (e) {
          if (!(e instanceof AuthError)) throw e;
          return send(
            res,
            400,
            'text/html; charset=utf-8',
            page('Twitch is nog niet ingesteld', 'Voer eerst "npm run setup:twitch" uit om je Client ID en secret op te slaan.'),
          );
        }
      }
      case '/auth/twitch/callback': {
        const result = await auth.handleCallback(query);
        const headers = { 'referrer-policy': 'no-referrer' };
        if (!result.ok) {
          return send(res, 400, 'text/html; charset=utf-8', page('Koppelen mislukt', result.reason), headers);
        }
        try {
          deps.onTwitchLogin?.();
        } catch (e) {
          log.error('Starting EventSub after login failed', { error: errName(e) });
        }
        return send(
          res,
          200,
          'text/html; charset=utf-8',
          page(`Twitch gekoppeld als ${result.login}`, 'Je kunt dit venster sluiten.'),
          headers,
        );
      }
      case '/auth/youtube': {
        const yt = deps.youtubeAuth;
        const notConfigured = () =>
          send(
            res,
            400,
            'text/html; charset=utf-8',
            page('YouTube is nog niet ingesteld', 'Voer eerst npm run setup:youtube uit om je Client ID en secret op te slaan.'),
          );
        if (!yt) return notConfigured();
        // Always log in with the current youtube.bin (setup may have run while the app was running).
        await yt.reload();
        try {
          res.writeHead(302, { location: yt.loginUrl(), 'cache-control': 'no-store' });
          return void res.end();
        } catch (e) {
          if (!(e instanceof AuthError)) throw e;
          return notConfigured();
        }
      }
      case '/auth/youtube/callback': {
        const yt = deps.youtubeAuth;
        const headers = { 'referrer-policy': 'no-referrer' };
        if (!yt) {
          return send(res, 400, 'text/html; charset=utf-8', page('Koppelen mislukt', 'YouTube is nog niet ingesteld.'), headers);
        }
        const result = await yt.handleCallback(query);
        if (!result.ok) {
          return send(res, 400, 'text/html; charset=utf-8', page('Koppelen mislukt', result.reason), headers);
        }
        try {
          deps.onYouTubeLogin?.();
        } catch (e) {
          log.error('Starting YouTube chat after login failed', { error: errName(e) });
        }
        return send(
          res,
          200,
          'text/html; charset=utf-8',
          page(`YouTube gekoppeld als ${result.channel}`, 'Je kunt dit venster sluiten.'),
          headers,
        );
      }
      default:
        return serveStatic(res, path);
    }
  }

  const server = createServer((req, res) => {
    route(req, res).catch((e) => {
      if (e instanceof BodyError) {
        if (!res.headersSent) sendStatus(res, e.status, { error: e.message });
        return;
      }
      log.error('Request failed', { error: errName(e) });
      if (!res.headersSent) send(res, 500, 'text/plain; charset=utf-8', 'Er ging iets mis');
      else res.end();
    });
  });

  const wss = new WebSocketServer({ noServer: true, maxPayload: 4096 });
  server.on('upgrade', (req, socket, head) => {
    const path = (req.url ?? '').split('?')[0];
    if (path !== '/live' || !allowed(req)) {
      socket.write(`HTTP/1.1 ${path === '/live' ? '403 Forbidden' : '404 Not Found'}\r\nConnection: close\r\n\r\n`);
      socket.destroy();
      return;
    }
    wss.handleUpgrade(req, socket, head, (ws) => onLiveClient(ws));
  });

  function onLiveClient(ws: WebSocket): void {
    let role: 'overlay' | 'chat' | 'stream' | null = null;
    let unsubscribe: (() => void) | null = null;
    const sendFrame = (f: ChatFrame | StreamDataFrame): void => {
      if (ws.readyState !== ws.OPEN) return;
      try {
        ws.send(JSON.stringify(f));
      } catch {
        // a failing socket must not affect the others
      }
    };
    const link = {
      send: (data: string): void => {
        if (ws.readyState !== ws.OPEN) return;
        try {
          ws.send(data);
        } catch {
          // a failing socket must not affect the others
        }
      },
    };
    const cleanup = (): void => {
      if (role === 'overlay') play.remove(link);
      unsubscribe?.();
      unsubscribe = null;
      if (role === 'overlay') status.overlayClients = Math.max(0, status.overlayClients - 1);
      else if (role === 'chat') status.chatClients = Math.max(0, status.chatClients - 1);
      role = null;
    };
    ws.on('message', (data) => {
      if (role === 'chat' || role === 'stream') return;
      try {
        const msg: unknown = JSON.parse(String(data));
        if (role === 'overlay') {
          play.reply(link, msg);
          return;
        }
        if (typeof msg !== 'object' || msg === null || (msg as { type?: unknown }).type !== 'hello') return;
        const wanted = (msg as { role?: unknown }).role;
        if (wanted === 'overlay') {
          role = 'overlay';
          status.overlayClients += 1;
          play.add(link);
        } else if (wanted === 'chat') {
          role = 'chat';
          status.chatClients += 1;
          sendFrame({ type: 'chatHistory', messages: deps.chat.history() });
          unsubscribe = deps.chat.subscribe(sendFrame);
        } else if (wanted === 'stream') {
          role = 'stream';
          sendFrame({ type: 'chatHistory', messages: deps.chat.history() });
          const offChat = deps.chat.subscribe(sendFrame);
          const offData = deps.streamData?.subscribe(sendFrame);
          unsubscribe = () => {
            offChat();
            offData?.();
          };
        }
      } catch {
        // ignore anything that is not a hello
      }
    });
    ws.on('error', () => {
      cleanup();
      ws.terminate();
    });
    ws.on('close', cleanup);
  }

  server.on('close', () => {
    for (const client of wss.clients) client.terminate();
    wss.close();
  });

  return server;
}
