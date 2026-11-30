import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { SecretStore, type Protector } from '../../src/twitch/secrets.ts';
import { saveYouTubeSetup, type YouTubeSecrets } from '../../src/youtube/secrets.ts';
import { loadConfig } from '../../src/config.ts';

const base64Protector: Protector = {
  async protect(plain) {
    return Buffer.from(Buffer.from(plain, 'utf8').toString('base64'), 'utf8');
  },
  async unprotect(data) {
    return Buffer.from(data.toString('utf8'), 'base64').toString('utf8');
  },
};

test('saveYouTubeSetup keeps the refresh token only when the client ID is unchanged', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'yt-setup-'));
  try {
    const store = new SecretStore<YouTubeSecrets>(join(dir, 'youtube.bin'), base64Protector);
    const warn = () => assert.fail('no warning expected');
    const full = { clientId: 'c1', clientSecret: 's1', refreshToken: 'rt', channelTitle: 'My Channel' };
    await store.save(full);
    await saveYouTubeSetup(store, 'c1', 's2', warn);
    assert.deepEqual(await store.load(), { ...full, clientSecret: 's2' });
    await saveYouTubeSetup(store, 'c2', 's3', warn);
    assert.deepEqual(await store.load(), { clientId: 'c2', clientSecret: 's3' });
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('saveYouTubeSetup works when no file exists yet', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'yt-setup-'));
  try {
    const store = new SecretStore<YouTubeSecrets>(join(dir, 'youtube.bin'), base64Protector);
    await saveYouTubeSetup(store, 'c', 's', () => assert.fail('no warning expected'));
    assert.deepEqual(await store.load(), { clientId: 'c', clientSecret: 's' });
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('saveYouTubeSetup overwrites an unreadable youtube.bin with a Dutch warning', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'yt-setup-'));
  try {
    const path = join(dir, 'youtube.bin');
    await new SecretStore<YouTubeSecrets>(path, base64Protector).save({ clientId: 'old', clientSecret: 'old-secret', refreshToken: 'rt' });
    let broken = true;
    const flaky: Protector = {
      protect: (p) => base64Protector.protect(p),
      async unprotect(d) {
        if (broken) throw new Error('DPAPI: PowerShell exited with code 1');
        return base64Protector.unprotect(d);
      },
    };
    const warnings: string[] = [];
    const store = new SecretStore<YouTubeSecrets>(path, flaky);
    await saveYouTubeSetup(store, 'new', 'new-secret', (m) => warnings.push(m));
    assert.equal(warnings.length, 1);
    assert.match(warnings[0]!, /youtube\.bin kon niet worden gelezen/);
    assert.ok(!warnings[0]!.includes('old-secret'));
    broken = false;
    assert.deepEqual(await store.load(), { clientId: 'new', clientSecret: 'new-secret' });
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('config has the YouTube paths and URLs, with an env override for the API URL', () => {
  const c = loadConfig({ STREAM_CREDITS_DATA_DIR: join('x', 'data') });
  assert.equal(c.youtubeSecretsPath, join('x', 'data', 'youtube.bin'));
  assert.equal(c.googleOauthUrl, 'https://accounts.google.com/o/oauth2/v2/auth');
  assert.equal(c.googleTokenUrl, 'https://oauth2.googleapis.com/token');
  assert.equal(c.youtubeApiUrl, 'https://www.googleapis.com/youtube/v3');
  const o = loadConfig({ STREAM_CREDITS_DATA_DIR: 'x', YOUTUBE_API_URL: 'http://127.0.0.1:9/yt' });
  assert.equal(o.youtubeApiUrl, 'http://127.0.0.1:9/yt');
});
