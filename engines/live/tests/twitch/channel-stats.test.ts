import { test } from 'node:test';
import assert from 'node:assert/strict';
import { fetchLatestFollower, fetchSubTotal, type HelixDeps } from '../../src/twitch/channel-stats.ts';

function deps(answer: () => Response | Promise<Response>, over: Partial<HelixDeps['auth']> = {}) {
  const urls: string[] = [];
  const warnings: string[] = [];
  const d: HelixDeps = {
    auth: { accessToken: async () => 'SECRET', clientId: 'cid', userId: '42', hasScope: () => true, ...over } as HelixDeps['auth'],
    fetch: (async (url: string) => (urls.push(url), answer())) as unknown as typeof fetch,
    log: { info() {}, warn: (m: string, x?: unknown) => void warnings.push(m + JSON.stringify(x)), error() {} },
    helixUrl: 'https://helix.test',
  };
  return { d, urls, warnings };
}

test('reads the newest follower and the sub total', async () => {
  const f = deps(() => Response.json({ total: 9, data: [{ user_name: 'EmmaJTV' }] }));
  assert.equal(await fetchLatestFollower(f.d), 'EmmaJTV');
  assert.equal(await fetchSubTotal(f.d), 9);
  assert.deepEqual(f.urls, [
    'https://helix.test/channels/followers?broadcaster_id=42&first=1',
    'https://helix.test/subscriptions?broadcaster_id=42&first=1',
  ]);
});

test('null on every failure, without the token in the log', async () => {
  for (const answer of [() => new Response('', { status: 401 }), () => new Response('x'), () => Promise.reject(new Error('SECRET')), () => Response.json({ data: [] })]) {
    const f = deps(answer);
    assert.equal(await fetchLatestFollower(f.d), null);
    assert.equal(await fetchSubTotal(f.d), null);
    assert.ok(!f.warnings.join().includes('SECRET'));
  }
});

test('no request without the followers scope or a login', async () => {
  const f = deps(() => Response.json({}), { hasScope: () => false });
  assert.equal(await fetchLatestFollower(f.d), null);
  const g = deps(() => Response.json({}), { userId: null });
  assert.equal(await fetchSubTotal(g.d), null);
  assert.equal(f.urls.length + g.urls.length, 0);
});
