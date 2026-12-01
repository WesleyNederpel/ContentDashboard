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

/** Which fields hold a saved value. The answers carry only flags, never values. */
function isSet(platform: KeyPlatform, name: string, s: Obj): boolean {
  if (platform === 'discord') return name === 'token' ? s.has_token === true : name === 'channel_id' ? s.channel === true : s.user === true;
  if (s.connected === true) return true; // connected = every required field is saved
  // The app's own keys count once saved, even before the account is connected.
  return s.has_app === true && (name === 'client_key' || name === 'client_secret' || name === 'app_secret') && platform !== 'youtube' && platform !== 'twitch';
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

export type DonoView = { label: string; tone: 'ok' | 'warn' | 'bad' | 'off'; showForm: boolean; canRemove: boolean };

/** The DonoLink key row (live engine `/api/status`); the key itself is never shown, only the state. */
export function donolinkView(state: string | undefined, info: unknown): DonoView {
  const i = obj(info);
  const days = typeof i.daysLeft === 'number' ? i.daysLeft : null;
  const scopes = Array.isArray(i.missingScopes) ? i.missingScopes.map(str) : [];
  const s = state ?? '';
  const needsKey = ['not_configured', 'invalid_key', 'missing_scopes', 'expiring'].includes(s);
  const canRemove = s !== '' && s !== 'not_configured';
  switch (s) {
    case 'not_configured':
      return { label: 'Not set up', tone: 'off', showForm: needsKey, canRemove };
    case 'checking':
      return { label: 'Checking', tone: 'warn', showForm: needsKey, canRemove };
    case 'connected':
      return { label: str(i.name) ? `Linked as ${str(i.name)}` : 'Linked', tone: 'ok', showForm: needsKey, canRemove };
    case 'expiring':
      return { label: days === null ? 'Key expires soon' : days <= 0 ? 'Key expires today' : `Key expires in ${days} ${days === 1 ? 'day' : 'days'}`, tone: 'warn', showForm: needsKey, canRemove };
    case 'missing_scopes':
      return { label: `Key is missing permissions: ${scopes.join(', ')}`, tone: 'bad', showForm: needsKey, canRemove };
    case 'invalid_key':
      return { label: 'Key invalid or expired', tone: 'bad', showForm: needsKey, canRemove };
    case 'error':
      return { label: 'DonoLink unreachable', tone: 'bad', showForm: needsKey, canRemove };
    default:
      return { label: 'Unknown', tone: 'off', showForm: false, canRemove: false };
  }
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
