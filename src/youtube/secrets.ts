import { saveClientSetup, type SecretStore } from '../twitch/secrets.ts';

export interface YouTubeSecrets {
  clientId: string;
  clientSecret: string;
  refreshToken?: string;
  channelTitle?: string;
}

/** Used by `npm run setup:youtube`; same rules as saveSetupSecrets. */
export function saveYouTubeSetup(
  store: SecretStore<YouTubeSecrets>,
  clientId: string,
  clientSecret: string,
  warn: (message: string) => void,
): Promise<void> {
  return saveClientSetup(
    store,
    clientId,
    clientSecret,
    warn,
    'Het bestaande youtube.bin kon niet worden gelezen; het wordt overschreven. Log daarna opnieuw in via /auth/youtube.',
  );
}
