import type { SecretStore } from '../twitch/secrets.ts';

export interface YouTubeSecrets {
  clientId: string;
  clientSecret: string;
  refreshToken?: string;
  channelTitle?: string;
}

/**
 * Used by `npm run setup:youtube`. An unreadable youtube.bin is overwritten after a warning;
 * the refresh token survives only when the client ID is unchanged.
 */
export async function saveYouTubeSetup(
  store: SecretStore<YouTubeSecrets>,
  clientId: string,
  clientSecret: string,
  warn: (message: string) => void,
): Promise<void> {
  let existing: YouTubeSecrets | null = null;
  try {
    existing = await store.load();
  } catch {
    warn('Het bestaande youtube.bin kon niet worden gelezen; het wordt overschreven. Log daarna opnieuw in via /auth/youtube.');
  }
  // A new client invalidates the old refresh token; keep it only when the client ID is unchanged.
  const keep = existing && existing.clientId === clientId ? existing : {};
  await store.save({ ...keep, clientId, clientSecret });
}
