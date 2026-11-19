import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { SecretStore, type Protector, type TwitchSecrets } from '../../src/twitch/secrets.ts';
import { TwitchAuth, AuthError, SCOPES, OPTIONAL_SCOPES, REDIRECT_URI } from '../../src/twitch/auth.ts';
import type { Logger } from '../../src/log.ts';

const OAUTH = 'https://oauth.test/oauth2';
const CLIENT_SECRET = 'client-secret-XYZ';
const SCOPE_LIST: string[] = [...SCOPES];

const b64: Protector = {
  async protect(p) {
    return Buffer.from(Buffer.from(p).toString('base64'));
  },
  async unprotect(d) {
    return Buffer.from(d.toString(), 'base64').toString();
  },
};

interface Call {
  url: string;
  method: string;
  body: string;
  auth: string | null;
}
type Handler = (c: Call) => { status: number; json?: unknown } | Error;

function harness(
  handlers: Handler[],
  initial: TwitchSecrets | null,
  startMs = Date.parse('2026-03-01T12:00:00Z'),
  timers: { setInterval?: typeof setInterval; clearInterval?: typeof clearInterval } = {},
) {
  const dir = mkdtempSync(join(tmpdir(), 'sec-auth-'));
  const store = new SecretStore(join(dir, 'secrets.bin'), b64);
  const calls: Call[] = [];
  const lines: string[] = [];
  let nowMs = startMs;
  const push = (m: string, meta?: Record<string, unknown>) => lines.push(`${m} ${JSON.stringify(meta ?? {})}`);
  const log: Logger = { info: push, warn: push, error: push };
  const queue = [...handlers];
  const fakeFetch = (async (input: string | URL | Request, init?: RequestInit) => {
    const headers = new Headers(init?.headers);
    const call: Call = {
      url: String(input),
      method: init?.method ?? 'GET',
      body: String(init?.body ?? ''),
      auth: headers.get('authorization'),
    };
    calls.push(call);
    const h = queue.shift();
    if (!h) throw new Error('unexpected fetch ' + call.url);
    const r = h(call);
    if (r instanceof Error) throw r;
    return new Response(r.json === undefined ? null : JSON.stringify(r.json), { status: r.status });
  }) as typeof fetch;
  const auth = new TwitchAuth({ secrets: store, fetch: fakeFetch, log, oauthUrl: OAUTH, now: () => new Date(nowMs), ...timers });
  return {
    auth,
    store,
    calls,
    lines,
    advance(ms: number) {
      nowMs += ms;
    },
    async seed() {
      if (initial) await store.save(initial);
    },
    cleanup() {
      rmSync(dir, { recursive: true, force: true });
    },
  };
}

const base: TwitchSecrets = { clientId: 'cid', clientSecret: CLIENT_SECRET };
const validateOk =
  (expires = 10000, scopes = SCOPE_LIST): Handler =>
  () => ({
    status: 200,
    json: { client_id: 'cid', login: 'wesleynederpel', user_id: '42', scopes, expires_in: expires },
  });
const tokenOk =
  (access: string, refresh: string, expires = 14000): Handler =>
  () => ({
    status: 200,
    json: { access_token: access, refresh_token: refresh, expires_in: expires, scope: SCOPE_LIST, token_type: 'bearer' },
  });

test('init without secrets is not_configured', async () => {
  const h = harness([], null);
  try {
    await h.seed();
    assert.equal(await h.auth.init(), 'not_configured');
    assert.equal(h.auth.state, 'not_configured');
    assert.equal(h.auth.clientId, null);
  } finally {
    h.cleanup();
  }
});

test('init with client id but no token is needs_login', async () => {
  const h = harness([], base);
  try {
    await h.seed();
    assert.equal(await h.auth.init(), 'needs_login');
    assert.equal(h.auth.clientId, 'cid');
    await assert.rejects(h.auth.accessToken(), AuthError);
  } finally {
    h.cleanup();
  }
});

test('init with a valid token validates and becomes ok', async () => {
  const h = harness([validateOk()], { ...base, accessToken: 'at1', refreshToken: 'rt1' });
  try {
    await h.seed();
    assert.equal(await h.auth.init(), 'ok');
    assert.equal(h.auth.userId, '42');
    assert.equal(h.auth.login, 'wesleynederpel');
    assert.equal(h.calls[0]!.url, `${OAUTH}/validate`);
    assert.equal(h.calls[0]!.auth, 'OAuth at1');
    assert.equal(await h.auth.accessToken(), 'at1');
  } finally {
    h.cleanup();
  }
});

test('init refreshes when validate returns 401', async () => {
  const h = harness(
    [() => ({ status: 401 }), tokenOk('at2', 'rt2'), validateOk()],
    { ...base, accessToken: 'at1', refreshToken: 'rt1' },
  );
  try {
    await h.seed();
    assert.equal(await h.auth.init(), 'ok');
    const refresh = h.calls[1]!;
    assert.equal(refresh.url, `${OAUTH}/token`);
    const p = new URLSearchParams(refresh.body);
    assert.equal(p.get('grant_type'), 'refresh_token');
    assert.equal(p.get('refresh_token'), 'rt1');
    assert.equal((await h.store.load())?.refreshToken, 'rt2');
    assert.equal(await h.auth.accessToken(), 'at2');
  } finally {
    h.cleanup();
  }
});

test('init refreshes when expires_in is below 300', async () => {
  const h = harness(
    [validateOk(120), tokenOk('at2', 'rt2'), validateOk()],
    { ...base, accessToken: 'at1', refreshToken: 'rt1' },
  );
  try {
    await h.seed();
    assert.equal(await h.auth.init(), 'ok');
    assert.equal(new URLSearchParams(h.calls[1]!.body).get('grant_type'), 'refresh_token');
    assert.equal(await h.auth.accessToken(), 'at2');
  } finally {
    h.cleanup();
  }
});

test('loginUrl contains client_id, redirect_uri, response_type, scopes, state and force_verify', async () => {
  const h = harness([], base);
  try {
    await h.seed();
    await h.auth.init();
    const u = new URL(h.auth.loginUrl());
    assert.equal(`${u.origin}${u.pathname}`, `${OAUTH}/authorize`);
    assert.equal(u.searchParams.get('client_id'), 'cid');
    assert.equal(u.searchParams.get('redirect_uri'), REDIRECT_URI);
    assert.equal(u.searchParams.get('response_type'), 'code');
    assert.equal(u.searchParams.get('scope'), 'user:read:chat channel:read:subscriptions bits:read moderator:read:followers');
    assert.equal(u.searchParams.get('force_verify'), 'true');
    assert.match(u.searchParams.get('state')!, /^[0-9a-f]{64}$/);
    assert.notEqual(new URL(h.auth.loginUrl()).searchParams.get('state'), u.searchParams.get('state'));
  } finally {
    h.cleanup();
  }
});

test('a token without the optional followers scope still logs in as ok, and hasScope says false', async () => {
  const h = harness([tokenOk('at1', 'rt1'), validateOk(10000, SCOPE_LIST)], base);
  try {
    await h.seed();
    await h.auth.init();
    assert.deepEqual(h.auth.scopes, []);
    const state = new URL(h.auth.loginUrl()).searchParams.get('state')!;
    const r = await h.auth.handleCallback(new URLSearchParams({ code: 'c', state }));
    assert.equal(r.ok, true);
    assert.equal(h.auth.state, 'ok');
    assert.equal(h.auth.hasScope(OPTIONAL_SCOPES[0]), false);
  } finally {
    h.cleanup();
  }
});

test('after validation with the followers scope, hasScope says true', async () => {
  const h = harness([validateOk(10000, [...SCOPE_LIST, 'moderator:read:followers'])], {
    ...base,
    accessToken: 'at1',
    refreshToken: 'rt1',
  });
  try {
    await h.seed();
    await h.auth.init();
    assert.equal(h.auth.state, 'ok');
    assert.equal(h.auth.hasScope(OPTIONAL_SCOPES[0]), true);
  } finally {
    h.cleanup();
  }
});

test('handleCallback rejects unknown or expired state and stores nothing', async () => {
  const h = harness([], base);
  try {
    await h.seed();
    await h.auth.init();
    const unknown = await h.auth.handleCallback(new URLSearchParams({ code: 'c', state: 'nope' }));
    assert.equal(unknown.ok, false);
    const state = new URL(h.auth.loginUrl()).searchParams.get('state')!;
    h.advance(10 * 60 * 1000 + 1000);
    const expired = await h.auth.handleCallback(new URLSearchParams({ code: 'c', state }));
    assert.equal(expired.ok, false);
    assert.equal(h.calls.length, 0);
    assert.equal((await h.store.load())?.accessToken, undefined);
    assert.equal(h.auth.state, 'needs_login');
  } finally {
    h.cleanup();
  }
});

test('handleCallback exchanges the code, validates and stores tokens', async () => {
  const h = harness([tokenOk('at1', 'rt1'), validateOk()], base);
  try {
    await h.seed();
    await h.auth.init();
    const state = new URL(h.auth.loginUrl()).searchParams.get('state')!;
    const r = await h.auth.handleCallback(new URLSearchParams({ code: 'the-code', state }));
    assert.deepEqual(r, { ok: true, login: 'wesleynederpel' });
    const tokenCall = h.calls[0]!;
    assert.equal(tokenCall.method, 'POST');
    assert.equal(tokenCall.url, `${OAUTH}/token`);
    const p = new URLSearchParams(tokenCall.body);
    assert.equal(p.get('grant_type'), 'authorization_code');
    assert.equal(p.get('code'), 'the-code');
    assert.equal(p.get('redirect_uri'), REDIRECT_URI);
    assert.equal(p.get('client_id'), 'cid');
    assert.equal(h.calls[1]!.url, `${OAUTH}/validate`);
    const saved = await h.store.load();
    assert.equal(saved?.accessToken, 'at1');
    assert.equal(saved?.refreshToken, 'rt1');
    assert.equal(saved?.userId, '42');
    assert.equal(saved?.login, 'wesleynederpel');
    assert.equal(h.auth.state, 'ok');
    const again = await h.auth.handleCallback(new URLSearchParams({ code: 'x', state }));
    assert.equal(again.ok, false, 'state is single-use');
  } finally {
    h.cleanup();
  }
});

test('handleCallback rejects a token missing a required scope and stores nothing', async () => {
  const h = harness([tokenOk('at1', 'rt1'), validateOk(10000, ['user:read:chat'])], base);
  try {
    await h.seed();
    await h.auth.init();
    const state = new URL(h.auth.loginUrl()).searchParams.get('state')!;
    const r = await h.auth.handleCallback(new URLSearchParams({ code: 'c', state }));
    assert.equal(r.ok, false);
    const saved = await h.store.load();
    assert.equal(saved?.accessToken, undefined);
    assert.equal(saved?.refreshToken, undefined);
    assert.equal(h.auth.state, 'needs_login');
  } finally {
    h.cleanup();
  }
});

test('refresh after a 401 stores new tokens; failure gives needs_login and AuthError', async () => {
  const h = harness(
    [validateOk(), tokenOk('at2', 'rt2'), () => ({ status: 400, json: { message: 'Invalid refresh token' } })],
    { ...base, accessToken: 'at1', refreshToken: 'rt1' },
  );
  try {
    await h.seed();
    await h.auth.init();
    assert.equal(await h.auth.refresh(), true);
    assert.equal(await h.auth.accessToken(), 'at2');
    assert.equal((await h.store.load())?.refreshToken, 'rt2');
    assert.equal(await h.auth.refresh(), false);
    assert.equal(h.auth.state, 'needs_login');
    await assert.rejects(h.auth.accessToken(), AuthError);
    assert.ok(h.lines.some((l) => l.includes('needs_login')));
  } finally {
    h.cleanup();
  }
});

test('accessToken refreshes a token that is about to expire', async () => {
  const h = harness(
    [validateOk(1000), tokenOk('at2', 'rt2', 14000)],
    { ...base, accessToken: 'at1', refreshToken: 'rt1' },
  );
  try {
    await h.seed();
    await h.auth.init();
    h.advance(800 * 1000);
    assert.equal(await h.auth.accessToken(), 'at2');
  } finally {
    h.cleanup();
  }
});

test('secrets never reach the logger', async () => {
  const h = harness(
    [
      () => ({ status: 401 }),
      tokenOk('AT-SECRET-1', 'RT-SECRET-1'),
      validateOk(),
      tokenOk('AT-SECRET-2', 'RT-SECRET-2'),
      () => new Error('network down'),
      () => ({ status: 400, json: { message: 'bad' } }),
    ],
    { ...base, accessToken: 'AT-OLD', refreshToken: 'RT-OLD' },
  );
  try {
    await h.seed();
    await h.auth.init();
    await h.auth.refresh();
    await h.auth.handleCallback(new URLSearchParams({ code: 'c', state: 'bad' }));
    await h.auth.refresh();
    await h.auth.refresh();
    const all = h.lines.join('\n');
    for (const s of [CLIENT_SECRET, 'AT-SECRET-1', 'RT-SECRET-1', 'AT-SECRET-2', 'RT-SECRET-2', 'AT-OLD', 'RT-OLD']) {
      assert.ok(!all.includes(s), `log leaked ${s}`);
    }
    assert.ok(h.lines.length > 0);
  } finally {
    h.cleanup();
  }
});

test('a 503 on refresh keeps the stored tokens and sets error', async () => {
  const h = harness([validateOk(), () => ({ status: 503 })], { ...base, accessToken: 'at1', refreshToken: 'rt1' });
  try {
    await h.seed();
    await h.auth.init();
    assert.equal(await h.auth.refresh(), false);
    assert.equal(h.auth.state, 'error');
    assert.equal((await h.store.load())?.refreshToken, 'rt1');
  } finally {
    h.cleanup();
  }
});

test('a 500 on validate does not trigger a refresh', async () => {
  const h = harness([() => ({ status: 500 })], { ...base, accessToken: 'at1', refreshToken: 'rt1' });
  try {
    await h.seed();
    assert.equal(await h.auth.init(), 'error');
    assert.equal(h.calls.length, 1);
    assert.equal((await h.store.load())?.refreshToken, 'rt1');
  } finally {
    h.cleanup();
  }
});

test('accessToken recovers from the error state after a network failure', async () => {
  const h = harness([() => new Error('network down'), validateOk()], { ...base, accessToken: 'at1', refreshToken: 'rt1' });
  try {
    await h.seed();
    assert.equal(await h.auth.init(), 'error');
    assert.equal(await h.auth.accessToken(), 'at1');
    assert.equal(h.auth.state, 'ok');
  } finally {
    h.cleanup();
  }
});

test('hourly validation retries from the error state', async () => {
  let tick: () => void = () => {};
  const h = harness([() => new Error('down'), validateOk()], { ...base, accessToken: 'at1', refreshToken: 'rt1' }, undefined, {
    setInterval: ((fn: () => void) => {
      tick = fn;
      return { unref() {} };
    }) as unknown as typeof setInterval,
    clearInterval: (() => {}) as typeof clearInterval,
  });
  try {
    await h.seed();
    await h.auth.init();
    assert.equal(h.auth.state, 'error');
    h.auth.startHourlyValidation();
    tick();
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(h.auth.state, 'ok');
  } finally {
    h.cleanup();
  }
});

test('a failing save after a successful refresh does not reject and keeps the tokens in memory', async () => {
  const h = harness([validateOk(), tokenOk('at2', 'rt2')], { ...base, accessToken: 'at1', refreshToken: 'rt1' });
  try {
    await h.seed();
    await h.auth.init();
    h.store.save = async () => {
      throw new Error('disk full');
    };
    assert.equal(await h.auth.refresh(), true);
    assert.equal(await h.auth.accessToken(), 'at2');
    assert.ok(h.lines.some((l) => l.includes('could not be saved')));
  } finally {
    h.cleanup();
  }
});

test('handleCallback still succeeds in memory when saving fails', async () => {
  const h = harness([tokenOk('at1', 'rt1'), validateOk()], base);
  try {
    await h.seed();
    await h.auth.init();
    h.store.save = async () => {
      throw new Error('dpapi failed');
    };
    const state = new URL(h.auth.loginUrl()).searchParams.get('state')!;
    const r = await h.auth.handleCallback(new URLSearchParams({ code: 'c', state }));
    assert.equal(r.ok, true);
    assert.equal(h.auth.state, 'ok');
    assert.equal(await h.auth.accessToken(), 'at1');
  } finally {
    h.cleanup();
  }
});

test('unreadable secrets.bin: error state with one clear log line, retried every 5 min until it loads', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'sec-unreadable-'));
  try {
    const path = join(dir, 'secrets.bin');
    await new SecretStore(path, b64).save({ ...base, accessToken: 'at1', refreshToken: 'rt1' });
    let broken = true;
    const flaky: Protector = {
      protect: (p) => b64.protect(p),
      async unprotect(d) {
        if (broken) throw new Error('DPAPI: PowerShell exited with code 1');
        return b64.unprotect(d);
      },
    };
    const lines: string[] = [];
    const push = (m: string, meta?: Record<string, unknown>) => lines.push(`${m} ${JSON.stringify(meta ?? {})}`);
    const intervals: Array<{ fn: () => void; ms: number; cleared: boolean }> = [];
    let fetches = 0;
    const auth = new TwitchAuth({
      secrets: new SecretStore(path, flaky),
      fetch: (async () => {
        fetches++;
        const body = { client_id: 'cid', login: 'wesleynederpel', user_id: '42', scopes: SCOPE_LIST, expires_in: 10000 };
        return new Response(JSON.stringify(body), { status: 200 });
      }) as typeof fetch,
      log: { info: push, warn: push, error: push },
      oauthUrl: OAUTH,
      setInterval: ((fn: () => void, ms: number) => {
        const t = { fn, ms, cleared: false, unref() {} };
        intervals.push(t);
        return t;
      }) as unknown as typeof setInterval,
      clearInterval: ((t: { cleared: boolean }) => {
        t.cleared = true;
      }) as unknown as typeof clearInterval,
    });
    let recovered = 0;
    auth.onRecovered = () => void recovered++;

    assert.equal(await auth.init(), 'error');
    assert.equal(auth.secretsUnreadable, true);
    assert.equal(auth.clientId, null);
    assert.throws(() => auth.loginUrl(), AuthError);
    assert.equal(lines.length, 1);
    assert.match(lines[0]!, /secrets\.bin/);
    assert.match(lines[0]!, /npm run setup:twitch/);
    assert.match(lines[0]!, /"error":"Error"/);
    assert.ok(!lines[0]!.includes('PowerShell'), 'only the error name is logged');
    assert.equal(intervals.length, 1);
    assert.equal(intervals[0]!.ms, 5 * 60_000);

    intervals[0]!.fn(); // still broken: nothing new in the log
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(lines.length, 1);
    assert.equal(auth.secretsUnreadable, true);
    assert.equal(recovered, 0);

    broken = false;
    intervals[0]!.fn();
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(auth.secretsUnreadable, false);
    assert.equal(auth.state, 'ok');
    assert.equal(auth.clientId, 'cid');
    assert.equal(auth.userId, '42');
    assert.equal(fetches, 1);
    assert.equal(recovered, 1);
    assert.equal(intervals[0]!.cleared, true);
    assert.ok(!lines.join('\n').includes(CLIENT_SECRET));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('starting is true until init has finished, on every path', async () => {
  const h = harness([], null);
  try {
    assert.equal(h.auth.starting, true);
    await h.auth.init();
    assert.equal(h.auth.starting, false);
  } finally {
    h.cleanup();
  }
});
