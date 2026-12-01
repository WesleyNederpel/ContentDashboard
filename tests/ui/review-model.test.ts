import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  actionPath,
  approveText,
  cardSignature,
  createPendingGuard,
  pairState,
  postCaption,
  reviewActionState,
  reviewEngineMessage,
  reviewItems,
  type ReviewItem,
} from '../../ui/screens/review-model.ts';

const CUT = 'RENDER ok\nPOST  caption: Dikke clutch #wesleynederpel\nPOST  title: Clutch\nWARNING: post: x';
const stream = { kind: 'stream', vod: '123', cid: 'c01', name: 'c01', title: 'Stream · Clutch', state: 'preview', version: 2, file: 'clip-v2.mp4', pc: 'PC', cut_plan: CUT, pair: null };
const inbox = { kind: 'inbox', name: 'a b', title: 'My clip', state: 'preview', version: 1, file: 'a b-v1.mp4', pc: 'PC', cut_plan: '', pair: null, long: false };
const pairOf = (over: Record<string, unknown> = {}) => ({
  ...stream,
  pair: {
    round: 1,
    pending: [],
    failed: [],
    failed_why: {},
    a: { v: 1, file: 'clip-v1.mp4', pc: 'PC', note: 'calm', cut_plan: CUT },
    b: { v: 2, file: 'clip-v2.mp4', pc: 'PC', note: 'loud', cut_plan: '' },
    ...over,
  },
});
const one = (raw: unknown): ReviewItem => {
  const [item] = reviewItems([raw]);
  assert.ok(item);
  return item;
};

test('action paths: stream item and inbox item, encoded per part', () => {
  assert.equal(one(stream).actionPath('approve'), '/api/streams/123/clips/c01/approve');
  assert.equal(one(inbox).actionPath('approve'), '/api/inbox-clips/a%20b/approve');
  assert.equal(actionPath(one(inbox), 'feedback'), '/api/inbox-clips/a%20b/feedback');
  assert.equal(actionPath(one({ ...inbox, name: 'x/y?#é' }), 'reject'), '/api/inbox-clips/x%2Fy%3F%23%C3%A9/reject');
  assert.equal(actionPath(one({ ...stream, vod: '1 2', cid: 'c/1' }), 'pick'), '/api/streams/1%202/clips/c%2F1/pick');
});

test('reviewItems: not an array gives nothing; single and pair kinds', () => {
  assert.deepEqual(reviewItems(null), []);
  assert.deepEqual(reviewItems({ error: 'x' }), []);
  assert.equal(one(stream).kind, 'single');
  assert.equal(one(pairOf()).kind, 'pair');
  assert.notEqual(one(stream).key, one(inbox).key);
});

test('pair with both previews: two sides with Pick buttons', () => {
  const ps = pairState(one(pairOf()))!;
  assert.equal(ps.canPick, true);
  assert.deepEqual(ps.sides.map((s) => s.side), ['a', 'b']);
  assert.deepEqual(ps.sides.map((s) => s.button), ['pick', 'pick']);
  assert.equal(ps.sides[0]!.note, 'calm');
});

test('pair with B failed: B shows Retry, A offers a plain Approve', () => {
  const ps = pairState(one({ ...pairOf({ failed: ['b'], failed_why: { b: 'ffmpeg died.' }, b: null }), state: 'preview failed: b' }))!;
  assert.equal(ps.failed, true);
  assert.equal(ps.canPick, false);
  const [a, b] = ps.sides;
  assert.equal(b!.status.kind, 'failed');
  assert.equal(b!.status.text, 'B failed: ffmpeg died.');
  assert.equal(b!.button, 'retry');
  assert.equal(a!.button, 'approve');
});

test('pair state after Retry: being made again, nothing to pick; pending renders', () => {
  const ps = pairState(one({ ...pairOf({ failed: ['b'], pending: ['a'] }), state: 'rendering' }))!;
  assert.equal(ps.sides[0]!.status.text, 'A is rendering.');
  assert.equal(ps.sides[1]!.status.text, 'B is being made again.');
  assert.equal(ps.canPick, false);
  assert.deepEqual(ps.sides.map((s) => s.button), ['none', 'none']);
});

test('a side that is missing says so; a side on another PC has no video', () => {
  const ps = pairState(one(pairOf({ a: null, b: { v: 2, file: null, pc: 'LAPTOP', note: '', cut_plan: '' } })))!;
  assert.equal(ps.sides[0]!.status.text, 'No A yet.');
  assert.equal(ps.sides[1]!.elsewhere, 'v2 is on LAPTOP.');
  assert.equal(ps.canPick, false);
  assert.equal(ps.sides[1]!.button, 'none');
});

test('after a pick the card is single (pair null) and has no pair state', () => {
  const item = one({ ...stream, pair: null });
  assert.equal(item.kind, 'single');
  assert.equal(pairState(item), null);
});

test('approveText: stream, inbox and long', () => {
  assert.deepEqual(approveText(one(stream), 2, 'clip-v2.mp4'), [
    'Approve v2 of Stream · Clutch?',
    'The preview is moved as it is to output/clip.mp4 (no second render) and its other versions are deleted. Its inbox fragment goes to the Recycle Bin.',
  ]);
  assert.equal(
    approveText(one(inbox), 1, 'a b-v1.mp4')[1],
    'The preview is moved as it is to output/a b.mp4 (no second render) and its other versions are deleted. Its source files in inbox/ go to the Recycle Bin.',
  );
  assert.equal(
    approveText(one({ ...inbox, long: true }), 3, 'talk-v3.mp4')[1],
    'The preview is moved as it is to OneDrive\\ClipEditor Long\\talk.mp4 (no second render, not in the posting queue) and its other versions are deleted. Its downloaded stream footage goes to the Recycle Bin.',
  );
});

test('postCaption: the POST lines of the cut plan; none gives null', () => {
  assert.deepEqual(postCaption(CUT), { caption: 'Dikke clutch #wesleynederpel', own: [], head: 'title: Clutch', warnings: ['x'] });
  const own = postCaption('POST  caption: A\nPOST  tiktok caption: B\nPOST  game: GTA V');
  assert.deepEqual(own, { caption: 'A', own: ['tiktok caption: B'], head: 'game: GTA V', warnings: [] });
  assert.equal(postCaption('RENDER ok'), null);
  assert.equal(postCaption(undefined), null);
});

test('a caption with <script> and emoji stays literal text', () => {
  const c = postCaption('POST  caption: "q" <script>alert(1)</script> 🎮 #wesleynederpel');
  assert.equal(c!.caption, '"q" <script>alert(1)</script> 🎮 #wesleynederpel');
});

test('reviewActionState: disabled only while the key is pending', () => {
  const pending = new Set<string>();
  assert.deepEqual(reviewActionState(pending, 'k'), { disabled: false });
  pending.add('k');
  assert.deepEqual(reviewActionState(pending, 'k'), { disabled: true });
  assert.deepEqual(reviewActionState(pending, 'other'), { disabled: false });
});

test('reviewEngineMessage: running none; every other state (or no entry) says not running, with the reason as a sentence', () => {
  assert.equal(reviewEngineMessage([{ name: 'clip', state: 'running' }]), null);
  assert.equal(reviewEngineMessage([{ name: 'clip', state: 'starting' }]), 'The clip engine is starting.');
  for (const state of ['crashed', 'port_in_use', 'off', 'missing_runtime']) {
    assert.equal(reviewEngineMessage([{ name: 'clip', state }]), 'The clip engine is not running.', state);
    assert.equal(reviewEngineMessage([{ name: 'clip', state, reason: 'Python 3.12 not found' }]), 'The clip engine is not running. Python 3.12 not found.', state);
    assert.equal(reviewEngineMessage([{ name: 'clip', state, reason: 'exited with code 1.' }]), 'The clip engine is not running. Exited with code 1.', state);
  }
  assert.equal(reviewEngineMessage([]), 'The clip engine is not running.');
  assert.equal(reviewEngineMessage([{ name: 'live', state: 'running' }]), 'The clip engine is not running.');
});

test('reviewEngineMessage: the real "not configured" shell status asks for the ClipEditor folder', () => {
  const real = [{ name: 'clip', state: 'off', reason: 'not configured' }];
  assert.equal(reviewEngineMessage(real), 'No ClipEditor folder is set on this PC. Choose it in Settings → This PC.');
  assert.equal(reviewEngineMessage(real, { inSettings: true }), 'No ClipEditor folder is set on this PC. Choose it under This PC below.');
});

test('cardSignature ignores everything but the item, so a pending action never rebuilds the card', () => {
  const guard = createPendingGuard();
  const item = one(stream);
  const before = cardSignature(item);
  guard.begin(item.key);
  assert.equal(cardSignature(one(stream)), before); // a poll while pending: same signature, same node
  assert.notEqual(cardSignature(one({ ...stream, version: 3 })), before);
});

test('pending guard: a second begin on the same key is refused; end releases it; keys are independent', () => {
  const guard = createPendingGuard();
  assert.equal(guard.begin('k'), true);
  assert.equal(guard.begin('k'), false);
  assert.equal(guard.begin('other'), true);
  assert.deepEqual(reviewActionState(guard.keys, 'k'), { disabled: true });
  guard.end('k');
  assert.deepEqual(reviewActionState(guard.keys, 'k'), { disabled: false });
  assert.equal(guard.begin('k'), true);
});
