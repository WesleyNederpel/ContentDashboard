import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export interface Config {
  host: '127.0.0.1';
  port: number;
  dataDir: string;
  dbPath: string;
  logDir: string;
  secretsPath: string;
  webRoot: string;
  ownLogin: string;
  eventsubUrl: string;
  helixUrl: string;
  oauthUrl: string;
  youtubeSecretsPath: string;
  googleOauthUrl: string;
  googleTokenUrl: string;
  youtubeApiUrl: string;
  donolinkApiUrl: string;
  donolinkSecretsPath: string;
}

export function loadConfig(env: NodeJS.ProcessEnv): Config {
  const dataDir = env.STREAM_CREDITS_DATA_DIR
    ? env.STREAM_CREDITS_DATA_DIR
    : env.APPDATA
      ? join(env.APPDATA, 'stream-end-credits')
      : null;
  if (!dataDir) {
    throw new Error('Cannot determine the data directory: set STREAM_CREDITS_DATA_DIR (APPDATA is not available).');
  }
  const repoRoot = resolve(fileURLToPath(new URL('..', import.meta.url)));
  return {
    host: '127.0.0.1',
    port: 4790,
    dataDir,
    dbPath: join(dataDir, 'credits.db'),
    logDir: join(dataDir, 'logs'),
    secretsPath: join(dataDir, 'secrets.bin'),
    webRoot: env.STREAM_CREDITS_WEB_ROOT || join(repoRoot, 'dist', 'web'),
    ownLogin: 'wesleynederpel',
    eventsubUrl: env.TWITCH_EVENTSUB_URL || 'wss://eventsub.wss.twitch.tv/ws',
    helixUrl: env.TWITCH_HELIX_URL || 'https://api.twitch.tv/helix',
    oauthUrl: 'https://id.twitch.tv/oauth2',
    youtubeSecretsPath: join(dataDir, 'youtube.bin'),
    googleOauthUrl: 'https://accounts.google.com/o/oauth2/v2/auth',
    googleTokenUrl: 'https://oauth2.googleapis.com/token',
    youtubeApiUrl: env.YOUTUBE_API_URL || 'https://www.googleapis.com/youtube/v3',
    donolinkApiUrl: env.DONOLINK_API_URL || 'https://donolink.nl/api/v1',
    donolinkSecretsPath: join(dataDir, 'donolink.bin'),
  };
}
