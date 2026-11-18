import { loadConfig } from './config.ts';
import { Store } from './db/store.ts';
import { Ingest } from './domain/ingest.ts';
import { SessionManager } from './domain/sessions.ts';
import { createLogger } from './log.ts';
import { createApp } from './server/app.ts';
import type { AppStatus } from './status.ts';
import { TwitchAuth } from './twitch/auth.ts';
import { EventSubClient } from './twitch/eventsub.ts';
import { SecretStore, dpapiProtector } from './twitch/secrets.ts';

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

const auth = new TwitchAuth({
  secrets: new SecretStore(config.secretsPath, dpapiProtector),
  fetch,
  log,
  oauthUrl: config.oauthUrl,
});
await auth.init();

const status: AppStatus = {
  twitch: auth.state === 'ok' ? 'connecting' : auth.state,
  twitchLogin: auth.login,
  overlayClients: 0,
};
const eventsub = new EventSubClient({ auth, ingest, status, log, config });
// An unreadable secrets.bin is retried by auth; once it loads, EventSub starts like after a login.
auth.onRecovered = () => eventsub.start();

const server = createApp({ store, auth, status, config, log, onTwitchLogin: () => eventsub.start() });
server.on('error', (e) => crash('Server error', e));
await new Promise<void>((resolve) => server.listen(config.port, config.host, resolve));
log.info(`Server listening on http://${config.host}:${config.port}`, { twitch: status.twitch });

// start() connects when auth is ok and otherwise only reflects the auth state in the status.
eventsub.start();
const stopValidation = auth.startHourlyValidation();

function shutdown(signal: string): void {
  log.info(`Received ${signal}; shutting down`);
  stopValidation();
  eventsub.stop();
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
    if (typeof m === 'object' && m !== null && (m as { type?: unknown }).type === 'shutdown') shutdown('supervisor shutdown');
  });
}
