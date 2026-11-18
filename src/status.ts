export interface AppStatus {
  twitch: 'not_configured' | 'needs_login' | 'connecting' | 'connected' | 'error';
  twitchLogin: string | null;
  overlayClients: number;
  chatClients: number;
  youtube: 'not_configured' | 'needs_login' | 'idle' | 'connected' | 'error';
}
