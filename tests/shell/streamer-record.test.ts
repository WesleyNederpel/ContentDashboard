import { test } from 'node:test';
import assert from 'node:assert/strict';
import { fillStreamerRecord, postStreamer, type StreamerFetch } from '../../shell/streamer-record.ts';

type Call = { url: string; method: string; headers: Record<string, string>; body?: string };

/** A fake clip engine: GET /api/settings answers `settings`; POST /api/streams/settings answers 200. */
function engine(settings: unknown, opts: { getStatus?: number; postStatus?: number; fail?: boolean } = {}) {
  const calls: Call[] = [];
  const fetchFn: StreamerFetch = async (url, init = {}) => {
    calls.push({ url, method: init.method ?? 'GET', headers: init.headers ?? {}, ...(init.body !== undefined ? { body: init.body } : {}) });
    if (opts.fail) throw new Error('connect ECONNREFUSED');
    const post = (init.method ?? 'GET') === 'POST';
    const status = post ? (opts.postStatus ?? 200) : (opts.getStatus ?? 200);
    return { status, json: async () => (post ? { streamer: 'HOME' } : settings) };
  };
  return { calls, fetchFn };
}

const BASE = 'http://127.0.0.1:8765';

test('fillStreamerRecord: empty record and streams on → posts {"streamer": true} once', async () => {
  const e = engine({ streams: { streamer: '', processor: 'HOME' }, this_pc: 'HOME' });
  assert.deepEqual(await fillStreamerRecord(true, e.fetchFn, BASE), { result: 'posted' });
  assert.equal(e.calls.length, 2);
  assert.equal(e.calls[0]!.url, `${BASE}/api/settings`);
  assert.equal(e.calls[0]!.method, 'GET');
  const post = e.calls[1]!;
  assert.equal(post.url, `${BASE}/api/streams/settings`);
  assert.equal(post.method, 'POST');
  assert.deepEqual(JSON.parse(post.body ?? ''), { streamer: true });
  assert.equal(post.headers['X-ClipEditor'], '1');
  assert.equal(post.headers['Content-Type'], 'application/json');
});

test('fillStreamerRecord: a missing streamer field counts as empty', async () => {
  const e = engine({ streams: { processor: 'HOME' }, this_pc: 'HOME' });
  assert.deepEqual(await fillStreamerRecord(true, e.fetchFn, BASE), { result: 'posted' });
  assert.equal(e.calls.filter((c) => c.method === 'POST').length, 1);
});

test('fillStreamerRecord: another PC named → no post (never overwritten)', async () => {
  const e = engine({ streams: { streamer: 'LAPTOP' }, this_pc: 'HOME' });
  assert.deepEqual(await fillStreamerRecord(true, e.fetchFn, BASE), { result: 'kept' });
  assert.equal(e.calls.filter((c) => c.method === 'POST').length, 0);
});

test('fillStreamerRecord: streams off on this PC → no request at all', async () => {
  const e = engine({ streams: { streamer: '' } });
  assert.deepEqual(await fillStreamerRecord(false, e.fetchFn, BASE), { result: 'off' });
  assert.equal(e.calls.length, 0);
});

test('fillStreamerRecord: fetch failure → failed, never throws, no post', async () => {
  const e = engine(null, { fail: true });
  const r = await fillStreamerRecord(true, e.fetchFn, BASE);
  assert.equal(r.result, 'failed');
  assert.match(r.error ?? '', /ECONNREFUSED/);
  assert.equal(e.calls.filter((c) => c.method === 'POST').length, 0);
});

test('fillStreamerRecord: GET not 200 or unusable body → failed, no post', async () => {
  const a = engine({ streams: { streamer: '' } }, { getStatus: 500 });
  assert.equal((await fillStreamerRecord(true, a.fetchFn, BASE)).result, 'failed');
  assert.equal(a.calls.length, 1);
  const b = engine('garbage');
  assert.equal((await fillStreamerRecord(true, b.fetchFn, BASE)).result, 'failed');
  assert.equal(b.calls.length, 1);
});

test('fillStreamerRecord: POST refused → failed', async () => {
  const e = engine({ streams: { streamer: '' } }, { postStatus: 403 });
  const r = await fillStreamerRecord(true, e.fetchFn, BASE);
  assert.equal(r.result, 'failed');
  assert.match(r.error ?? '', /403/);
});

test('postStreamer: posts {"streamer": false} for a switch-off that applied later; failures never throw', async () => {
  const e = engine({});
  assert.deepEqual(await postStreamer(false, e.fetchFn, BASE), { result: 'posted' });
  assert.equal(e.calls.length, 1);
  assert.equal(e.calls[0]!.url, `${BASE}/api/streams/settings`);
  assert.deepEqual(JSON.parse(e.calls[0]!.body ?? ''), { streamer: false });
  assert.equal(e.calls[0]!.headers['X-ClipEditor'], '1');
  assert.equal((await postStreamer(false, engine(null, { fail: true }).fetchFn, BASE)).result, 'failed');
});
