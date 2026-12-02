import type { DonoLinkInfo, DonoLinkState } from '../../engines/live/src/donolink/link.ts';
import { donolinkDetail, donolinkDot, donolinkLabel, donolinkShowsKeyForm } from '../../engines/live/web/panel/model.ts';
import { obj, str, type Obj } from './activity-model.ts';

/** The clip engine's login pages; they open in the system browser (the shell hands only these URLs over). */
const CLIP_LOGIN = { tiktok: 'http://localhost:8765/tiktok/login', youtube: 'http://localhost:8765/youtube/login' };

export const KEY_PLATFORMS = ['twitch', 'youtube', 'tiktok', 'instagram', 'discord'] as const;
export type KeyPlatform = (typeof KEY_PLATFORMS)[number];

export type KeyField = { name: string; label: string; type: 'password' | 'text'; placeholder: '' | 'saved'; value: ''; numeric?: boolean };
export type KeyFormView = {
  platform: KeyPlatform;
  title: string;
  route: string;
  fields: KeyField[];
  status: { text: string; tone: 'ok' | 'bad' };
  /** Extra status lines (YouTube's Google logins). */
  extra: string[];
  setup: string[];
  login?: { label: string; url: string; enabled: boolean };
};

// The old dashboard's FIELDS / SETUP tables (app.js) and SETTINGS_FIELDS (dashboard.py).
const FIELDS: Record<KeyPlatform, [name: string, label: string, secret: boolean][]> = {
  twitch: [['client_id', 'Client ID', true], ['client_secret', 'Client secret', true], ['login', 'Channel name', false]],
  youtube: [['api_key', 'API key', true], ['handle', 'Channel handle (@...)', false], ['client_id', 'OAuth client ID (retention)', true], ['client_secret', 'OAuth client secret (retention)', true]],
  tiktok: [['client_key', 'Client key', true], ['client_secret', 'Client secret', true]],
  instagram: [['app_secret', 'App secret', true], ['token', 'Access token (from the app dashboard)', true], ['account_id', 'Instagram account ID (for EA... tokens)', false]],
  discord: [['token', 'Bot token', true], ['channel_id', 'Channel ID', false], ['user_id', 'Your user ID', false]],
};

const TITLES: Record<KeyPlatform, string> = { twitch: 'Twitch', youtube: 'YouTube', tiktok: 'TikTok', instagram: 'Instagram', discord: 'Discord' };

const SETUP: Record<KeyPlatform, string[]> = {
  twitch: ['Register an application at dev.twitch.tv/console (category: Application Integration; OAuth redirect http://localhost)', 'Copy the Client ID and create a Client secret', 'Paste both + your channel name (the part after twitch.tv/)'],
  youtube: ['Google Cloud project: enable YouTube Data API v3', 'Credentials: API key', 'Paste the key + your channel handle', 'Retention (optional): also enable YouTube Analytics API; OAuth consent screen External, then Publish app; Credentials: OAuth client ID, type Desktop app; paste its client ID + secret, save, then Log in with Google (click past "unverified app" once)'],
  tiktok: ['TikTok developer app in Sandbox, platform Desktop', 'Login Kit redirect: http://localhost:8765/tiktok/callback/', 'Scopes user.info.basic + video.list, your account as target user', 'Paste the client key + secret, save, then Connect'],
  instagram: ['Meta developer app with the Instagram product (development mode)', 'Add your professional account as Instagram tester and accept', 'Generate a token in the app dashboard, step 2 (permissions incl. instagram_manage_insights)', 'Paste the app secret + token here', 'Token starts with EA (Unified login)? Also paste the Instagram account ID shown next to your account in step 2'],
  discord: ['Create a bot at discord.com/developers, copy its token, and invite it to your server', 'Discord, Advanced, Developer Mode; right-click the review channel and your name, Copy ID', 'Paste the token, the channel ID and your user ID, Save, then switch it On (the bot runs on the processor PC and keeps the dashboard running in the background)'],
};

/**
 * Which fields are known to hold a saved value. The answers carry only flags: `connected` covers the REQUIRED fields of
 * the engine's credentials table (YouTube api_key + handle, Instagram access token, Twitch all three), `has_app` the app
 * key/secret, YouTube's Google client counts once its login state is not "not set up". Anything else stays blank.
 */
function isSet(platform: KeyPlatform, name: string, s: Obj): boolean {
  const connected = s.connected === true;
  const app = s.has_app === true;
  switch (platform) {
    case 'discord':
      return name === 'token' ? s.has_token === true : name === 'channel_id' ? s.channel === true : s.user === true;
    case 'twitch':
      return connected;
    case 'tiktok':
      return app || connected;
    case 'instagram':
      return name === 'app_secret' ? app : name === 'token' ? connected : false;
    case 'youtube':
      return name === 'api_key' || name === 'handle' ? connected : str(s.analytics) !== '' && str(s.analytics) !== 'not set up';
  }
}

const LOGIN_TEXT = (v: string): string => (v === 'needs login' ? 'log in again with Google' : v);

/**
 * The key form of one platform. Every input starts empty (a stored value is never read back; the answers only have flags);
 * a saved field says "saved" in its placeholder.
 */
export function keyForm(platform: KeyPlatform, status: unknown): KeyFormView {
  const s = obj(status);
  const fields: KeyField[] = FIELDS[platform].map(([name, label, secret]) => ({
    name,
    label,
    type: secret ? 'password' : 'text',
    placeholder: isSet(platform, name, s) ? 'saved' : '',
    value: '',
    ...(platform === 'discord' && name !== 'token' ? { numeric: true } : {}),
  }));
  const view: KeyFormView = {
    platform,
    title: TITLES[platform],
    route: `/api/settings/${platform}`,
    fields,
    status: platform === 'discord' ? discordKeyStatus(s) : s.connected === true ? { text: 'connected', tone: 'ok' } : { text: 'not connected', tone: 'bad' },
    extra: [],
    setup: SETUP[platform],
  };
  if (platform === 'tiktok') view.login = { label: 'Connect TikTok', url: CLIP_LOGIN.tiktok, enabled: s.has_app === true };
  if (platform === 'youtube') {
    const analytics = str(s.analytics);
    view.login = { label: 'Log in with Google', url: CLIP_LOGIN.youtube, enabled: analytics !== '' && analytics !== 'not set up' };
    if (analytics) view.extra.push(`Retention: ${LOGIN_TEXT(analytics)}`);
    if (str(s.upload)) view.extra.push(`Uploads: ${LOGIN_TEXT(str(s.upload))}`);
  }
  return view;
}

function discordKeyStatus(s: Obj): KeyFormView['status'] {
  const all = s.has_token === true && s.channel === true && s.user === true;
  return all ? { text: 'saved', tone: 'ok' } : { text: 'not set', tone: 'bad' };
}

/** What a save sends: only the fields the user filled in (a blank field keeps its saved value on the engine). */
export function keyBody(values: Record<string, string>): Record<string, string> {
  const body: Record<string, string> = {};
  for (const [k, v] of Object.entries(values)) if (v.trim()) body[k] = v.trim();
  return body;
}

export type DiscordView = { status: string; tone: 'ok' | 'bad'; on: boolean; canTest: boolean };

export function discordView(data: unknown): DiscordView {
  const d = obj(data);
  const status = str(d.status) || 'unknown';
  const on = d.on === true;
  return { status, tone: status === 'connected' || status === 'connecting' ? 'ok' : 'bad', on, canTest: on };
}

/** The Browser posting form's request: the switch, plus a handle only when filled in (the route refuses an empty one). */
export function browserBody(on: boolean, tiktok: string, youtube: string): { on: boolean; tiktok?: string; youtube?: string } {
  const body: { on: boolean; tiktok?: string; youtube?: string } = { on };
  if (tiktok.trim()) body.tiktok = tiktok.trim();
  if (youtube.trim()) body.youtube = youtube.trim();
  return body;
}

export type DonoView = { label: string; tone: 'ok' | 'warn' | 'bad' | 'off'; detail: string | null; showForm: boolean; canRemove: boolean };

/** The DonoLink key row (live engine `/api/status`); the key itself is never shown, only the state. Labels come from the live panel's own model. */
export function donolinkView(state: string | undefined, info: unknown): DonoView {
  if (!state) return { label: 'Unknown', tone: 'off', detail: null, showForm: false, canRemove: false };
  const i = obj(info);
  const typed: DonoLinkInfo | null =
    Object.keys(i).length === 0
      ? null
      : {
          name: str(i.name) || null,
          keyPrefix: str(i.keyPrefix) || null,
          expiresAt: str(i.expiresAt) || null,
          daysLeft: typeof i.daysLeft === 'number' ? i.daysLeft : null,
          missingScopes: Array.isArray(i.missingScopes) ? i.missingScopes.map(str) : [],
        };
  const s = state as DonoLinkState;
  return { label: donolinkLabel(s, typed), tone: donolinkDot(s), detail: donolinkDetail(typed), showForm: donolinkShowsKeyForm(s), canRemove: s !== 'not_configured' };
}

/** The answer of `settings:pickClipFolder`. */
export type PickResult = { ok: true; path: string } | { ok: false; reason: 'cancelled' | 'missing' | 'no_clipeditor' | 'error'; message?: string };

export function clipFolderText(r: { ok: true } | { ok: false; reason: string; message?: string }): string {
  if (r.ok) return 'Saved. The clip engine is restarting.';
  switch (r.reason) {
    case 'cancelled':
      return '';
    case 'missing':
      return 'That folder does not exist.';
    case 'no_clipeditor':
      return 'That is not the ClipEditor folder: it has no CLAUDE.md and notes folder.';
    default:
      return `Could not save the folder${r.message ? `: ${r.message}` : '.'}`;
  }
}

/** The synced `streamer` record follows the Streams switch only once the switch really applied (a switch-off waiting for the stream keeps it). */
export function streamerUpdate(r: { applied: boolean; reason?: string }, on: boolean): { streamer: boolean } | null {
  return r.applied ? { streamer: on } : null;
}
