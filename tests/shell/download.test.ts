import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Readable } from 'node:stream';
import { join } from 'node:path';
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { downloadFile, fetchJson, isAllowedUrl, type HttpsGet, type HttpsResponse } from '../../shell/download.ts';

const GOOD = 'https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe';

function withDir(fn: (dir: string) => Promise<void>): () => Promise<void> {
  return async () => {
    const dir = mkdtempSync(join(tmpdir(), 'dl-test-'));
    try {
      await fn(dir);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  };
}

const ok = (body: Readable | string): HttpsResponse => ({ statusCode: 200, headers: {}, body: typeof body === 'string' ? Readable.from([Buffer.from(body)]) : body });
const redirect = (location: string): HttpsResponse => ({ statusCode: 302, headers: { location }, body: Readable.from([]) });

/** A fake get: `table` maps a URL to its response; anything else is a test failure. Records every URL asked. */
function fakeGet(table: Record<string, () => HttpsResponse>): HttpsGet & { asked: string[] } {
  const asked: string[] = [];
  const get = async (url: string) => {
    asked.push(url);
    const r = table[url];
    if (!r) throw new Error(`unexpected GET ${url}`);
    return r();
  };
  return Object.assign(get, { asked });
}

test('isAllowedUrl: https on an allowlisted host only', () => {
  assert.equal(isAllowedUrl(GOOD), true);
  assert.equal(isAllowedUrl('https://cas-bridge.xethub.hf.co/x'), true);
  assert.equal(isAllowedUrl('http://github.com/x'), false);
  assert.equal(isAllowedUrl('https://evil.example/x'), false);
  assert.equal(isAllowedUrl('https://github.com.evil.example/x'), false);
  assert.equal(isAllowedUrl('not a url'), false);
});

test(
  'downloadFile: a good download lands at the target, no .part left, progress reported',
  withDir(async (dir) => {
    const to = join(dir, 'tools', 'cloudflared.exe');
    const seen: Array<[number, number | null]> = [];
    await downloadFile(GOOD, to, { size: 5, get: fakeGet({ [GOOD]: () => ok('hello') }), onProgress: (d, t) => seen.push([d, t]) });
    assert.equal(readFileSync(to, 'utf8'), 'hello');
    assert.equal(existsSync(`${to}.part`), false);
    assert.deepEqual(seen.at(-1), [5, 5]);
  }),
);

test(
  'downloadFile: follows a redirect to an allowlisted host',
  withDir(async (dir) => {
    const to = join(dir, 'x.exe');
    const cdn = 'https://release-assets.githubusercontent.com/abc';
    const get = fakeGet({ [GOOD]: () => redirect(cdn), [cdn]: () => ok('data') });
    await downloadFile(GOOD, to, { get });
    assert.equal(readFileSync(to, 'utf8'), 'data');
    assert.deepEqual(get.asked, [GOOD, cdn]);
  }),
);

test(
  'downloadFile: a 302 to an http host is refused, nothing written',
  withDir(async (dir) => {
    const to = join(dir, 'x.exe');
    const get = fakeGet({ [GOOD]: () => redirect('http://evil.example/x') });
    await assert.rejects(downloadFile(GOOD, to, { get }), /refused redirect/);
    assert.equal(existsSync(to), false);
    assert.equal(existsSync(`${to}.part`), false);
    assert.deepEqual(get.asked, [GOOD]);
  }),
);

test(
  'downloadFile: a redirect to a non-allowlisted https host is refused',
  withDir(async (dir) => {
    const to = join(dir, 'x.exe');
    const get = fakeGet({ [GOOD]: () => redirect('https://evil.example/x') });
    await assert.rejects(downloadFile(GOOD, to, { get }), /refused redirect/);
    assert.deepEqual(get.asked, [GOOD]);
  }),
);

test('downloadFile: a first URL off the allowlist is refused without a request', async () => {
  const get = fakeGet({});
  await assert.rejects(downloadFile('https://evil.example/x', join(tmpdir(), 'never.exe'), { get }), /refused url/);
  assert.deepEqual(get.asked, []);
});

test(
  'downloadFile: more than 5 redirects is refused',
  withDir(async (dir) => {
    const table: Record<string, () => HttpsResponse> = {};
    for (let i = 0; i < 7; i++) table[`https://github.com/r${i}`] = () => redirect(`https://github.com/r${i + 1}`);
    await assert.rejects(downloadFile('https://github.com/r0', join(dir, 'x'), { get: fakeGet(table) }), /too many redirects/);
  }),
);

test(
  'downloadFile: a wrong size is refused and a good old file stays as it was',
  withDir(async (dir) => {
    const to = join(dir, 'model.onnx');
    writeFileSync(to, 'old good file');
    await assert.rejects(downloadFile(GOOD, to, { size: 26_530_309, get: fakeGet({ [GOOD]: () => ok('short') }) }), /wrong size/);
    assert.equal(readFileSync(to, 'utf8'), 'old good file');
    assert.equal(existsSync(`${to}.part`), false);
  }),
);

test(
  'downloadFile: a stream cut off halfway leaves no .part and no target',
  withDir(async (dir) => {
    const to = join(dir, 'x.exe');
    let n = 0;
    const body = new Readable({
      read() {
        if (n++ === 0) this.push(Buffer.from('half'));
        else this.destroy(new Error('ECONNRESET'));
      },
    });
    await assert.rejects(downloadFile(GOOD, to, { get: fakeGet({ [GOOD]: () => ok(body) }) }), /ECONNRESET/);
    assert.equal(existsSync(`${to}.part`), false);
    assert.equal(existsSync(to), false);
  }),
);

test('downloadFile: a non-200 answer is an error', async () => {
  const get = fakeGet({ [GOOD]: () => ({ statusCode: 404, headers: {}, body: Readable.from([]) }) });
  await assert.rejects(downloadFile(GOOD, join(tmpdir(), 'never-404.exe'), { get }), /HTTP 404/);
});

test('fetchJson: parses the answer and sends the headers given', async () => {
  const api = 'https://api.github.com/repos/lay295/TwitchDownloader/releases/latest';
  let headers: Record<string, string> = {};
  const get: HttpsGet = async (_url, h) => {
    headers = h;
    return ok('{"assets":[]}');
  };
  assert.deepEqual(await fetchJson(api, { get, headers: { Accept: 'application/vnd.github+json' } }), { assets: [] });
  assert.equal(headers['Accept'], 'application/vnd.github+json');
  assert.equal(headers['User-Agent'], 'stream-app');
});

test('fetchJson: refuses a URL off the allowlist', async () => {
  await assert.rejects(fetchJson('https://evil.example/api', { get: fakeGet({}) }), /refused url/);
});
