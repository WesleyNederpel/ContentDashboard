import { createServer, type IncomingMessage, type Server, type ServerResponse } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { extname, resolve, sep } from 'node:path';
import { WebSocketServer, type WebSocket } from 'ws';
import type { ChatHub } from '../chat/hub.ts';
import type { ChatFrame } from '../chat/types.ts';
import type { Config } from '../config.ts';
import type { Store } from '../db/store.ts';
import { buildCredits, selectSnapshotSession } from '../domain/snapshot.ts';
import { loadSettings } from '../domain/settings.ts';
import type { Logger } from '../log.ts';
import type { AppStatus } from '../status.ts';
import { AuthError, type TwitchAuth } from '../twitch/auth.ts';
import type { YouTubeAuth } from '../youtube/auth.ts';

export interface AppDeps {
  store: Store;
  auth: TwitchAuth;
  status: AppStatus;
  config: Config;
  log: Logger;
  chat: ChatHub;
  now?: () => Date;
  /** Called after a successful Twitch login (the app starts EventSub here). */
  onTwitchLogin?: () => void;
  youtubeAuth?: YouTubeAuth;
  /** Called after a successful YouTube login (the app starts the live-chat poller here). */
  onYouTubeLogin?: () => void;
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

  // A login lost after startup (failed refresh) shows up here before the chat reader's next check.
  function youtubeStatus(): AppStatus['youtube'] {
    const state = deps.youtubeAuth?.state;
    return state === 'needs_login' || state === 'not_configured' ? state : status.youtube;
  }

  function sessionSummary() {
    const s = store.getOpenSession();
    if (!s) return null;
    let subs = 0;
    let giftsubs = 0;
    let bits = 0;
    for (const e of store.events(s.id)) {
      if (e.type === 'sub' || e.type === 'resub') {
        if (!e.gifted) subs += 1;
      }
      else if (e.type === 'giftsub') giftsubs += e.amount;
      else if (e.type === 'cheer') bits += e.amount;
    }
    return {
      id: s.id,
      startedAt: s.startedAt.toISOString(),
      chatters: store.chatCounts(s.id).length,
      subs,
      giftsubs,
      bits,
    };
  }

  function credits() {
    const at = now();
    const session = selectSnapshotSession(store, at);
    const payload = buildCredits({
      session,
      chat: session ? store.chatCounts(session.id) : [],
      events: session ? store.events(session.id) : [],
      settings: loadSettings(store),
      ownLogin: auth.login ?? config.ownLogin,
      now: at,
    });
    if (session) store.saveSnapshot(session.id, JSON.stringify(payload), at);
    return payload;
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

  async function route(req: IncomingMessage, res: ServerResponse): Promise<void> {
    if (!allowed(req)) return send(res, 403, 'text/plain; charset=utf-8', 'Niet toegestaan');
    if (req.method !== 'GET' && req.method !== 'HEAD') {
      return send(res, 405, 'text/plain; charset=utf-8', 'Methode niet toegestaan', { allow: 'GET, HEAD' });
    }
    const url = req.url ?? '/';
    const q = url.indexOf('?');
    const path = q === -1 ? url : url.slice(0, q);
    const query = new URLSearchParams(q === -1 ? '' : url.slice(q + 1));

    switch (path) {
      case '/api/credits':
        return sendJson(res, credits());
      case '/api/status':
        return sendJson(res, {
          // Auth changes after startup (refresh, hourly validation) must show up here too.
          twitch: auth.starting || auth.state === 'ok' ? status.twitch : auth.state,
          twitchLogin: status.twitchLogin,
          overlayClients: status.overlayClients,
          chatClients: status.chatClients,
          youtube: youtubeStatus(),
          session: sessionSummary(),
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
    let role: 'overlay' | 'chat' | null = null;
    let unsubscribe: (() => void) | null = null;
    const sendFrame = (f: ChatFrame): void => {
      if (ws.readyState !== ws.OPEN) return;
      try {
        ws.send(JSON.stringify(f));
      } catch {
        // a failing socket must not affect the others
      }
    };
    const cleanup = (): void => {
      unsubscribe?.();
      unsubscribe = null;
      if (role === 'overlay') status.overlayClients = Math.max(0, status.overlayClients - 1);
      else if (role === 'chat') status.chatClients = Math.max(0, status.chatClients - 1);
      role = null;
    };
    ws.on('message', (data) => {
      if (role !== null) return;
      try {
        const msg: unknown = JSON.parse(String(data));
        if (typeof msg !== 'object' || msg === null || (msg as { type?: unknown }).type !== 'hello') return;
        const wanted = (msg as { role?: unknown }).role;
        if (wanted === 'overlay') {
          role = 'overlay';
          status.overlayClients += 1;
        } else if (wanted === 'chat') {
          role = 'chat';
          status.chatClients += 1;
          sendFrame({ type: 'chatHistory', messages: deps.chat.history() });
          unsubscribe = deps.chat.subscribe(sendFrame);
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
