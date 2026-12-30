import { loadConfig } from './config.ts';
import { isStopMessage } from './ipc.ts';
import { rm } from 'node:fs/promises';
import { Store } from './db/store.ts';
import { Ingest } from './domain/ingest.ts';
import { SessionManager } from './domain/sessions.ts';
import { createLogger } from './log.ts';
import { BadgeCache } from './chat/badges.ts';
import { ChatHub } from './chat/hub.ts';
import { twitchChatSink } from './chat/twitch.ts';
import { DonoLinkLink, type DonoLinkSecrets } from './donolink/link.ts';
import { DonoLinkPoller } from './donolink/poller.ts';
import { createApp } from './server/app.ts';
import { StreamDataHub } from './server/stream-data.ts';
import type { AppStatus } from './status.ts';
import { TwitchAuth } from './twitch/auth.ts';
import { fetchLatestFollower, fetchSubTotal } from './twitch/channel-stats.ts';
import { fetchFollowers } from './twitch/followers.ts';
import { EventSubClient } from './twitch/eventsub.ts';
import { SecretStore, dpapiProtector } from './twitch/secrets.ts';
import { listen, startup } from './startup.ts';
import { YouTubeAuth } from './youtube/auth.ts';
import { YouTubeChat } from './youtube/chat.ts';
import type { YouTubeSecrets } from './youtube/secrets.ts';
import { httpOpenStream } from './youtube/stream.ts';

const config = loadConfig(process.env);
const log = createLogger(config.logDir);

// Log only the error name and code: messages can carry URLs or other data we keep out of logs.
function crash(kind: string, e: unknown): never {
  const code = typeof e === 'object' && e !== null && 'code' in e ? String((e as { code: unknown }).code) : undefined;
  log.error(`${kind}; the app stops`, { error: e instanceof Error ? e.name : 'Error', code });
  process.exit(1);
}
process.on('uncaughtException', (e) => crash('Uncaught exception', e));
process.on('unhandledRejection', (e) => crash('Unhandled promise rejection', e));

const store = Store.open(config.dbPath);
const sessions = new SessionManager(store);
const ingest = new Ingest(store, sessions);
const chatHub = new ChatHub();

// Constructing auth reads nothing yet; secrets.bin is only touched by auth.init() after listen.
const auth = new TwitchAuth({
  secrets: new SecretStore(config.secretsPath, dpapiProtector),
  fetch,
  log,
  oauthUrl: config.oauthUrl,
});

// 'connecting' while auth.init runs; /api/status also checks auth.starting.
const status: AppStatus = {
  twitch: 'connecting',
  twitchLogin: null,
  overlayClients: 0,
  chatClients: 0,
  youtube: 'not_configured',
};
const badges = new BadgeCache({ auth, fetch, log, helixUrl: config.helixUrl });
const eventsub = new EventSubClient({ auth, ingest, status, log, config, chat: twitchChatSink(chatHub, badges.resolve) });
// An unreadable secrets.bin is retried by auth; once it loads, EventSub starts like after a login.
// badges.load never throws (it logs), so it is fired without awaiting.
const onAuthed = (): void => {
  void badges.load();
  eventsub.start();
};
auth.onRecovered = onAuthed;

// YouTube has its own youtube.bin; like Twitch, it is only read by youtubeAuth.init() after startup.
const youtubeAuth = new YouTubeAuth({
  secrets: new SecretStore<YouTubeSecrets>(config.youtubeSecretsPath, dpapiProtector),
  fetch,
  log,
  config,
});
const youtubeChat = new YouTubeChat({
  auth: youtubeAuth,
  status,
  log,
  hub: chatHub,
  isLive: () => store.getOpenSession() !== null,
  fetch,
  openStream: httpOpenStream(fetch, config.youtubeApiUrl),
  apiUrl: config.youtubeApiUrl,
});

// DonoLink has its own donolink.bin; like the others, it is only read by link.init() after startup.
const donolinkLink = new DonoLinkLink({
  secrets: new SecretStore<DonoLinkSecrets>(config.donolinkSecretsPath, dpapiProtector),
  state: store,
  fetch,
  apiUrl: config.donolinkApiUrl,
  log,
  now: () => new Date(),
  removeFile: () => rm(config.donolinkSecretsPath, { force: true }),
});
const donolinkPoller = new DonoLinkPoller({
  store,
  sessions,
  link: donolinkLink,
  fetch,
  apiUrl: config.donolinkApiUrl,
  log,
  now: () => new Date(),
});
let donolinkRecheck: ReturnType<typeof setInterval> | null = null;

const helix = { auth, fetch, log, helixUrl: config.helixUrl };
const streamData = new StreamDataHub({
  store,
  log,
  latestFollower: () => fetchLatestFollower(helix),
  subTotal: () => fetchSubTotal(helix),
});

const server = createApp({
  store,
  auth,
  status,
  config,
  log,
  chat: chatHub,
  sessions,
  followers: (since, until) => fetchFollowers({ auth, fetch, log, helixUrl: config.helixUrl }, since, until),
  onTwitchLogin: onAuthed,
  youtubeAuth,
  onYouTubeLogin: () => youtubeChat.start(),
  streamData,
  donolink: { link: donolinkLink, refresh: (windowStart) => donolinkPoller.refresh(windowStart) },
});

let stopValidation: () => void = () => {};

function shutdown(signal: string): void {
  log.info(`Received ${signal}; shutting down`);
  stopValidation();
  eventsub.stop();
  youtubeChat.stop();
  donolinkPoller.stop();
  streamData.stop();
  if (donolinkRecheck) clearInterval(donolinkRecheck);
  server.close();
  server.closeAllConnections();
  store.close();
  process.exit(0);
}
process.on('SIGINT', () => shutdown('SIGINT'));
process.on('SIGTERM', () => shutdown('SIGTERM'));

// Under the supervisor (IPC channel) Windows cannot deliver SIGTERM gracefully: it sends a message instead.
if (process.send) {
  process.on('message', (m) => {
    if (isStopMessage(m)) shutdown('stop message');
  });
}

try {
  stopValidation = await startup({
    listen: async () => {
      await listen(server, config.port, config.host);
      server.on('error', (e) => crash('Server error', e));
      log.info(`Server listening on http://${config.host}:${config.port}`);
    },
    initAuth: async () => {
      await auth.init();
    },
    // start() connects when auth is ok and otherwise only reflects the auth state in the status.
    startEventSub: () => {
      void badges.load();
      eventsub.start();
    },
    startValidation: () => auth.startHourlyValidation(),
  });
} catch (e) {
  // In practice only listen fails here (code EADDRINUSE: another instance runs), before secrets.bin is read.
  crash('Startup failed', e);
}
log.info('Startup complete', { twitch: status.twitch });

// After Twitch is up: a YouTube failure must never affect it.
try {
  await youtubeAuth.init();
  youtubeChat.start();
} catch (e) {
  status.youtube = 'error';
  log.error('YouTube chat could not start', { error: e instanceof Error ? e.name : 'Error' });
}

// Last, and on its own: a DonoLink failure must never affect Twitch or YouTube.
try {
  await donolinkLink.init();
  donolinkPoller.start();
  donolinkRecheck = setInterval(() => void donolinkLink.recheck(), 3_600_000);
} catch (e) {
  log.error('DonoLink could not start', { error: e instanceof Error ? e.name : 'Error' });
}
