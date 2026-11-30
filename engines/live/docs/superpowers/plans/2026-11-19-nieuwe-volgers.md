# Nieuwe volgers Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a "Nieuwe volgers" credits section that lists every viewer who followed during the session, fetched from Twitch when the credits start.

**Architecture:** A new `src/twitch/followers.ts` pages `GET /helix/channels/followers` within a 1.5 s budget and never throws. `GET /api/credits` awaits it before `buildCredits`, which turns the list into a `followers` section (stored in the snapshot like every other section). The scope `moderator:read:followers` is requested but optional; `/api/status` reports whether the token has it so the panel can ask for a re-link.

**Tech Stack:** Node 26 with native TypeScript, `node:test`, `node:sqlite`, esbuild for the web bundles. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-11-19-nieuwe-volgers-design.md`

## Global Constraints

- Copy is Dutch, with no em dash or en dash anywhere (code comments, UI text, README).
- Panel label: `Nieuwe volgers`. Default title: `NIEUWE VOLGERS`. Section key: `followers`. On by default.
- Placement: after `chatters`, before `subs`, in the defaults and when inserted into saved settings.
- Status text under Twitch: `Opnieuw koppelen nodig voor Nieuwe volgers.`
- New scope `moderator:read:followers` is optional: a token without it stays `ok`; the three existing `SCOPES` stay required.
- Fetch budget 1.5 s overall (`1500` ms), at most 10 pages of `first=100` (1000 followers).
- Log lines carry no viewer names, tokens or response bodies (only error names and HTTP statuses).
- Test credits and the preview never call Twitch.
- Run `npm run typecheck` and `npm test` green before every commit.

## Review Focus

1. Twitch answers 401/403 (scope revoked, token expired mid-stream): the fetch returns `[]` with one warning and the credits play without the section. Pinned in Task 4 (`non-ok status`).
2. A panel tab opened before the upgrade saves 5 sections (no `followers`): the save succeeds and `followers` is inserted after `chatters`. Pinned in Task 1.
3. A follower whose login is the broadcaster, a default bot or an extra excluded account: not shown. Pinned in Task 2.
4. A malformed item in the Twitch response (missing `followed_at`, unparsable date, missing `user_name`): that item is skipped, the rest are shown. Pinned in Task 4.
5. A follow exactly at the session start is included; a follow after a closed session's end is left out. Pinned in Task 4.

---

### Task 1: `followers` section in the settings

**Files:**
- Modify: `src/domain/settings.ts`
- Test: `tests/domain/settings.test.ts`

**Interfaces:**
- Produces: `SectionKey` gains `'followers'`; `DEFAULT_SETTINGS.sections[1]` is `{ key: 'followers', enabled: true, limit: 0, title: 'NIEUWE VOLGERS' }`; `SECTION_LABELS.followers === 'Nieuwe volgers'`. The stored `limit` of `followers` is meaningless and never validated.

- [ ] **Step 1: Write the failing tests** (and update the existing order test at `tests/domain/settings.test.ts:30`, whose stored `bits, chatters` now loads as `['bits', 'chatters', 'followers', 'subs', 'giftsubs', 'donations']`)

```ts
test('defaults put followers after chatters and before subs', () => {
  assert.deepEqual(DEFAULT_SETTINGS.sections.map((s) => s.key), ['chatters', 'followers', 'subs', 'giftsubs', 'bits', 'donations']);
  const f = DEFAULT_SETTINGS.sections[1]!;
  assert.deepEqual(f, { key: 'followers', enabled: true, limit: 0, title: 'NIEUWE VOLGERS' });
  assert.equal(SECTION_LABELS.followers, 'Nieuwe volgers');
});

test('loadSettings inserts a missing followers section right after chatters', () => {
  // stored order: subs, chatters, giftsubs, bits, donations (no followers)
  // expect: ['subs', 'chatters', 'followers', 'giftsubs', 'bits', 'donations']
});

test('loadSettings puts followers first when the stored sections have no chatters either', () => {
  // stored: [bits, subs] -> ['followers', 'bits', 'subs', 'chatters', 'giftsubs', 'donations']
});

test('validateSettings accepts any limit for followers and keeps the default', () => {
  // followers with limit 0, 99 and missing -> ok, stored limit 0
});

test('validateSettings accepts a list missing only followers and inserts it after chatters', () => {
  // the 5 old sections in default order -> ok, followers at index 1, enabled true, title NIEUWE VOLGERS
});

test('validateSettings still rejects a duplicate or a missing non-followers section', () => {
  // message: 'Secties moet elk van de 6 onderdelen precies een keer bevatten.'
});
```

- [ ] **Step 2: Run to verify they fail**

Run: `node --test tests/domain/settings.test.ts`
Expected: FAIL (no `followers` key).

- [ ] **Step 3: Implement in `src/domain/settings.ts`**

- Add `'followers'` to `SectionKey`, `SECTION_KEYS` and `SECTION_LABELS`; add the default entry at index 1.
- `loadSettings`: when `followers` is not among `storedKeys`, splice it in right after `chatters` (index 0 if `chatters` is absent) before appending the other missing keys in default order. Update the doc comment.
- `validateSettings`: for `followers`, skip the `range(...)` limit check and use `def.limit`. If after the loop the only missing key is `followers`, insert its default after `chatters` (or first) instead of reporting an error. The count message uses `SECTION_KEYS.length` instead of the literal `5`.

- [ ] **Step 4: Run to verify they pass**

Run: `node --test tests/domain/settings.test.ts` then `npm run typecheck`
Expected: PASS. Typecheck fails only on `switch` exhaustiveness in `snapshot.ts` if any (fixed in Task 2); if so, continue to Task 2 before committing.

- [ ] **Step 5: Commit** (spec included, it is still untracked)

```bash
git add docs/superpowers/specs/2026-11-19-nieuwe-volgers-design.md src/domain/settings.ts tests/domain/settings.test.ts
git commit -m "feat(settings): add the Nieuwe volgers section after Actiefste chatters"
```

### Task 2: followers in `buildCredits`, demo followers, overlay rows without detail

**Files:**
- Modify: `src/domain/types.ts`, `src/domain/snapshot.ts`, `src/domain/testdata.ts`, `web/overlay/render.ts`
- Test: `tests/domain/snapshot.test.ts`, `tests/domain/testdata.test.ts`, `tests/web/render.test.ts`

**Interfaces:**
- Consumes: `SectionKey` `'followers'` (Task 1).
- Produces:
  - `export interface Follower { userId: string; login: string; name: string; followedAt: Date }` in `src/domain/types.ts`.
  - `buildCredits(input)` gains `followers?: Follower[]` (default `[]`).
  - `export function demoFollowers(end: Date): Follower[]` in `src/domain/testdata.ts`.

- [ ] **Step 1: Write the failing tests**

```ts
// snapshot.test.ts
test('followers section lists every follower, newest first, display name only', () => {
  // 12 followers (more than any limit), followers.limit = 0 in settings
  // rows.length === 12, rows[0].name is the latest followedAt, every row: { name, detail: '' } and no rank
  // section title comes from settings ('NIEUWE VOLGERS')
});
test('followers skips the broadcaster, default bots and extra excluded accounts (case-insensitive)', () => {
  // logins 'WesleyNederpel' (own), 'nightbot', 'Spammer' with extraExcluded ['spammer'] -> only the real follower
});
test('followers section is left out when disabled or when the list is empty', () => {});
test('equal followedAt sorts by name', () => {});

// testdata.test.ts
test('demoFollowers gives a handful of followers inside the last 180 minutes, with a 40-char name and an emoji name', () => {
  // 4 to 8 items, every followedAt in (end - 180 min, end], unique userIds, includes LONG and EMOJI names
});

// render.test.ts
test('a row with an empty detail renders no detail span', () => {});
```

- [ ] **Step 2: Run to verify they fail**

Run: `node --test tests/domain/snapshot.test.ts tests/domain/testdata.test.ts tests/web/render.test.ts`
Expected: FAIL (`followers` not accepted, `demoFollowers` not exported).

- [ ] **Step 3: Implement**

- `snapshot.ts`: `case 'followers'`: filter on `login.toLowerCase()` against `own` and `botLogins` (same rule as chatters), sort by `followedAt` descending then name ascending, no `slice`, map to `{ name, detail: '' }`.
- `testdata.ts`: `demoFollowers(end)` returns 5 fixed followers (ids `demo-follow-<name>`), reusing the `LONG` and `EMOJI` names (hoist them to module constants) plus three plain names, at distinct minutes within the session.
- `render.ts`: append the `detail` span only when `row.detail !== ''`.

- [ ] **Step 4: Run to verify they pass**

Run: `node --test tests/domain/snapshot.test.ts tests/domain/testdata.test.ts tests/web/render.test.ts` then `npm run typecheck`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/domain src/domain/types.ts web/overlay/render.ts tests/domain tests/web/render.test.ts
git commit -m "feat(credits): build the Nieuwe volgers section and demo followers"
```

### Task 3: optional scope `moderator:read:followers`

**Files:**
- Modify: `src/twitch/auth.ts`
- Test: `tests/twitch/auth.test.ts`

**Interfaces:**
- Produces: `export const OPTIONAL_SCOPES = ['moderator:read:followers'] as const`; public `scopes: string[]` on `TwitchAuth` (the scopes of the current token, `[]` before validation); `hasScope(scope: string): boolean`.

- [ ] **Step 1: Write the failing tests** (update the expectation at `tests/twitch/auth.test.ts:176` to `'user:read:chat channel:read:subscriptions bits:read moderator:read:followers'`)

```ts
test('a token without the optional followers scope still logs in as ok, and hasScope says false', async () => {
  // validate answers SCOPE_LIST (the 3 required) -> handleCallback ok, state 'ok', hasScope('moderator:read:followers') === false
});
test('after validation with the followers scope, hasScope says true', async () => {
  // validate answers [...SCOPE_LIST, 'moderator:read:followers'] -> init() then hasScope(...) === true
});
```

- [ ] **Step 2: Run to verify they fail**

Run: `node --test tests/twitch/auth.test.ts`
Expected: FAIL.

- [ ] **Step 3: Implement**

`loginUrl` requests `[...SCOPES, ...OPTIONAL_SCOPES].join(' ')`. The `missing` check in `handleCallback` stays on `SCOPES` only. Set `this.scopes = info.scopes` in `applyValidated` and in the success path of `handleCallback`.

- [ ] **Step 4: Run to verify they pass**

Run: `node --test tests/twitch/auth.test.ts` then `npm run typecheck`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/twitch/auth.ts tests/twitch/auth.test.ts
git commit -m "feat(twitch): request moderator:read:followers as an optional scope"
```

### Task 4: `fetchFollowers`

**Files:**
- Create: `src/twitch/followers.ts`
- Test: `tests/twitch/followers.test.ts`

**Interfaces:**
- Consumes: `Follower` (Task 2), `OPTIONAL_SCOPES` / `hasScope` (Task 3).
- Produces:

```ts
export interface FollowersDeps {
  auth: Pick<TwitchAuth, 'accessToken' | 'clientId' | 'userId' | 'hasScope'>;
  fetch: typeof fetch;
  log: Logger;
  helixUrl: string;
  timeoutMs?: number; // default 1500
  maxPages?: number;  // default 10
}
/** Followers with since <= followed_at (<= until when given), newest first. Never throws; [] on any failure. */
export async function fetchFollowers(deps: FollowersDeps, since: Date, until: Date | null): Promise<Follower[]>;
```

- [ ] **Step 1: Write the failing tests** (fake `fetch` returning Helix-shaped pages: `{ data: [{ user_id, user_login, user_name, followed_at }], pagination: { cursor? } }`)

```ts
test('requests broadcaster_id, first=100 and the auth headers', async () => {
  // url: `${helixUrl}/channels/followers?broadcaster_id=1001&first=100`; headers authorization 'Bearer <token>' and client-id
});
test('pages with after while the oldest item is still inside the session, then stops', async () => {
  // page 1 all inside + cursor, page 2 crosses `since` + cursor -> exactly 2 requests, second has after=<cursor>
  // result only items with followed_at >= since
});
test('a follow exactly at the session start is included; one after a closed session end is not', async () => {});
test('stops after maxPages pages', async () => {
  // every page full and inside, always a cursor -> 10 requests, 1000 followers
});
test('without the followers scope it returns [] and makes no request', async () => {});
test('no token or no userId returns [] with one warning and no request', async () => {});
test('a non-ok status returns [] and logs one warning with the status only', async () => {
  // 401 -> [], log line has { status: 401 } and no viewer names
});
test('a fetch that outlasts the time budget is aborted and returns []', async () => {
  // timeoutMs: 20, fetch waits for signal 'abort' -> resolves [] within ~200 ms, one warning
});
test('malformed items are skipped, the rest are kept', async () => {
  // missing followed_at, followed_at 'nope', missing user_name -> skipped
});
```

- [ ] **Step 2: Run to verify they fail**

Run: `node --test tests/twitch/followers.test.ts`
Expected: FAIL (module not found).

- [ ] **Step 3: Implement `src/twitch/followers.ts`**

One `AbortController` with a `setTimeout(timeoutMs)` covers all pages (cleared in `finally`); pass its `signal` to every `fetch` call and to `res.json()` reads. Twitch returns newest first, so stop paging when the page has no cursor, the oldest item on the page is older than `since`, or `maxPages` is reached. If the scope is missing, return `[]` silently (the Status tab reports it). Every other failure returns `[]` with one `log.warn('followers: ...', { status } | { error: errName })`.

- [ ] **Step 4: Run to verify they pass**

Run: `node --test tests/twitch/followers.test.ts` then `npm run typecheck`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/twitch/followers.ts tests/twitch/followers.test.ts
git commit -m "feat(twitch): fetch the session's followers within a 1.5 s budget"
```

### Task 5: wire into `/api/credits`, `/api/status` and `main.ts`

**Files:**
- Modify: `src/server/app.ts`, `src/main.ts`
- Test: `tests/server/app.test.ts`

**Interfaces:**
- Consumes: `fetchFollowers` (Task 4), `demoFollowers` (Task 2), `hasScope` (Task 3).
- Produces:
  - `AppDeps.followers?: (since: Date, until: Date | null) => Promise<Follower[]>` (default `async () => []`).
  - `/api/status` JSON gains `twitchFollowers: boolean` (`auth.hasScope('moderator:read:followers')`).

- [ ] **Step 1: Write the failing tests** (the test `auth` stub gains `hasScope`; `setup` accepts a `followers` dep)

```ts
test('GET /api/credits shows followers from deps.followers and stores them in the snapshot', async () => {
  // followers dep called once with (session.startedAt, null); section 'followers' rows; snapshot JSON equals payload
});
test('GET /api/credits still answers 200 with the other sections when deps.followers rejects', async () => {});
test('GET /api/credits without a session never calls deps.followers', async () => {});
test('test credits and the preview use demo followers and never call deps.followers', async () => {
  // GET /api/credits?test=1 and POST /api/preview -> followers section present, spy count 0
});
test('GET /api/status reports twitchFollowers from the token scopes', async () => {});
```

- [ ] **Step 2: Run to verify they fail**

Run: `node --test tests/server/app.test.ts`
Expected: FAIL.

- [ ] **Step 3: Implement**

- `app.ts`: `credits()` becomes `async`; when there is a session, `await deps.followers(session.startedAt, session.endedAt)` inside `try/catch` (a rejection logs one warning and uses `[]`), then `buildCredits({ ..., followers })`. `testCredits` passes `followers: demoFollowers(session.endedAt ?? at)`. The `/api/credits` case awaits `credits()`. Add `twitchFollowers` to `/api/status`.
- `main.ts`: pass `followers: (since, until) => fetchFollowers({ auth, fetch, log, helixUrl: config.helixUrl }, since, until)` to `createApp`.

- [ ] **Step 4: Run to verify they pass**

Run: `node --test tests/server/app.test.ts` then `npm run typecheck`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/server/app.ts src/main.ts tests/server/app.test.ts
git commit -m "feat(server): fetch followers when the credits start"
```

### Task 6: panel and README

**Files:**
- Modify: `web/panel/credits-tab.ts`, `web/panel/model.ts`, `web/panel/main.ts`, `README.md`
- Test: `tests/web/panel-model.test.ts`

**Interfaces:**
- Consumes: `/api/status` `twitchFollowers` (Task 5), `SECTION_LABELS.followers` (Task 1).
- Produces: `export function twitchDetail(login: string | null, state: AppStatus['twitch'], followersScope: boolean): string | null` in `web/panel/model.ts`.

- [ ] **Step 1: Write the failing tests**

```ts
test('twitchDetail adds the re-link hint only when connected without the followers scope', () => {
  assert.equal(twitchDetail('wesleynederpel', 'connected', false), 'Ingelogd als wesleynederpel. Opnieuw koppelen nodig voor Nieuwe volgers.');
  assert.equal(twitchDetail('wesleynederpel', 'connected', true), 'Ingelogd als wesleynederpel');
  assert.equal(twitchDetail(null, 'needs_login', false), null);
});
test('sectionLabel(followers) is Nieuwe volgers', () => {});
```

- [ ] **Step 2: Run to verify they fail**

Run: `node --test tests/web/panel-model.test.ts`
Expected: FAIL.

- [ ] **Step 3: Implement**

- `model.ts`: `twitchDetail` as tested.
- `main.ts`: `StatusPayload` gains `twitchFollowers: boolean`; `renderStatus` uses `twitchDetail(s.twitchLogin, s.twitch, s.twitchFollowers)`.
- `credits-tab.ts`: for `s.key === 'followers'` omit the `Aantal` field (keep the row's grid aligned with an empty placeholder of the same class if the layout needs it).
- `README.md`: the sections list gains Nieuwe volgers; a note that existing installs click "Opnieuw koppelen" once on the Status tab to grant `moderator:read:followers`.

- [ ] **Step 4: Verify**

Run: `npm run typecheck`, `npm test`, `npm run build:web`
Expected: all PASS. Then start the app (`npm start`), open the panel: Credits tab shows Nieuwe volgers after Actiefste chatters without an Aantal field; Testen preview shows the demo followers; Status tab shows the re-link hint while the token lacks the scope.

- [ ] **Step 5: Commit**

```bash
git add web/panel README.md tests/web/panel-model.test.ts
git commit -m "feat(panel): Nieuwe volgers section and re-link hint"
```
