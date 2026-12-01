const ENGINE_HOSTS = new Set(['127.0.0.1:4790', 'localhost:4790']);

function parse(url: string): URL | null {
  try {
    return new URL(url);
  } catch {
    return null;
  }
}

const CLIP_LOGIN_PATHS = new Set(['/tiktok/login', '/youtube/login']);

/** The login buttons (live `/auth/...`, clip `/tiktok/login`, `/youtube/login`): the only URLs we hand to the system browser. */
export function isAuthUrl(url: string): boolean {
  const u = parse(url);
  if (!u || u.protocol !== 'http:' || u.username || u.password) return false;
  if (ENGINE_HOSTS.has(u.host)) return u.pathname.startsWith('/auth/');
  return u.host === 'localhost:8765' && CLIP_LOGIN_PATHS.has(u.pathname);
}

/** The Activity screen's Twitch links: a VOD page (with its `?t=` time), over https, and nothing else of Twitch. */
export function isTwitchVodUrl(url: string): boolean {
  const u = parse(url);
  if (!u || u.protocol !== 'https:' || u.username || u.password || u.port) return false;
  return (u.hostname === 'www.twitch.tv' || u.hostname === 'twitch.tv') && /^\/videos\/\d+$/.test(u.pathname);
}

/** Subframes (the embedded panel) may only load pages of the live engine itself. */
export function isPanelFrameUrl(url: string): boolean {
  const u = parse(url);
  return !!u && u.protocol === 'http:' && u.host === '127.0.0.1:4790';
}

/** Any plain web link a screen shows (a post, a VOD, a note): http(s) without credentials opens in the system browser. */
export function isExternalBrowserUrl(url: string): boolean {
  const u = parse(url);
  return !!u && (u.protocol === 'http:' || u.protocol === 'https:') && !u.username && !u.password;
}
