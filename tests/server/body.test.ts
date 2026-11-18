import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Readable } from 'node:stream';
import type { IncomingMessage } from 'node:http';
import { BodyError, readJson } from '../../src/server/body.ts';

function fakeReq(body: string, contentType: string | null = 'application/json'): IncomingMessage {
  const r = Readable.from([Buffer.from(body)]) as unknown as IncomingMessage;
  r.headers = contentType === null ? {} : { 'content-type': contentType };
  return r;
}

test('readJson parses a JSON body', async () => {
  assert.deepEqual(await readJson(fakeReq('{"a":1}')), { a: 1 });
  assert.deepEqual(await readJson(fakeReq('[1]', 'application/json; charset=utf-8')), [1]);
});

test('invalid JSON → BodyError 400', async () => {
  await assert.rejects(readJson(fakeReq('{nope')), (e: unknown) => e instanceof BodyError && e.status === 400);
  await assert.rejects(readJson(fakeReq('')), (e: unknown) => e instanceof BodyError && e.status === 400);
});

test('a 20 KiB body → 413', async () => {
  const big = JSON.stringify({ x: 'a'.repeat(20 * 1024) });
  await assert.rejects(readJson(fakeReq(big)), (e: unknown) => e instanceof BodyError && e.status === 413);
});

test('text/plain → 415', async () => {
  await assert.rejects(readJson(fakeReq('{}', 'text/plain')), (e: unknown) => e instanceof BodyError && e.status === 415);
  await assert.rejects(readJson(fakeReq('{}', null)), (e: unknown) => e instanceof BodyError && e.status === 415);
});
