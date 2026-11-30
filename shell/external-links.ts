const ENGINE_HOSTS = new Set(['127.0.0.1:4790', 'localhost:4790']);

function parse(url: string): URL | null {
  try {
    return new URL(url);
  } catch {
    return null;
  }
}

/** The panel's login buttons (`/auth/twitch`, `/auth/youtube`): the only URLs we hand to the system browser. */
export function isAuthUrl(url: string): boolean {
  const u = parse(url);
  return !!u && u.protocol === 'http:' && !u.username && !u.password && ENGINE_HOSTS.has(u.host) && u.pathname.startsWith('/auth/');
}

/** Subframes (the embedded panel) may only load pages of the live engine itself. */
export function isPanelFrameUrl(url: string): boolean {
  const u = parse(url);
  return !!u && u.protocol === 'http:' && u.host === '127.0.0.1:4790';
}
