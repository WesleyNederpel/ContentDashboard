# Chat Overlay (Fase 7) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the nutty.gg multichat with a `/chat` page served by the existing app, showing Twitch chat (from the existing EventSub connection) and YouTube chat (direct from Google) in arrival order.

**Architecture:** A new `src/chat/` module holds the display-message model, an in-memory history hub (last 50) and the Twitch chat normaliser; the existing `EventSubClient` passes chat notifications to it through an optional sink, next to (not instead of) the credits path. The server broadcasts `chat`/`chatRemove` frames over the existing `/live` WebSocket to clients that say `hello` with `role: 'chat'`. A new `src/youtube/` module (own DPAPI file, own OAuth, live-chat finder, stream reader) feeds the same hub. The page in `web/chat/` renders messages through a pure render function into DOM nodes built with `textContent` only.

**Tech Stack:** Node 26 with erasable TypeScript, `node:test`, `ws` 8.23.0, esbuild 0.28.2 (existing `scripts/build-web.ts`), Twitch EventSub/Helix, YouTube Data API v3.

**Spec:** `docs/superpowers/specs/2026-11-18-chat-design.md`

## Global Constraints

- Server listens only on `127.0.0.1:4790`; every HTTP route and `/live` keep the existing `allowed()` Origin/Host check.
- Secrets only in DPAPI files. YouTube uses its own file `%APPDATA%\stream-end-credits\youtube.bin`; `secrets.bin` and the Twitch auth code do not change.
- Chat text and author names never go to the database or the logs. Log lines carry only types, counts, statuses and error names.
- Everything network-facing is injectable (`fetch`, timers, sockets, stream opener) and tested without network.
- Visible text in Dutch. Code, comments and log lines in English (existing convention).
- The credits path (`normalize` → `Ingest`) stays unchanged in behaviour: only Twitch chatters count; shared-chat messages from other channels still do not count.
- History: last **50** messages, memory only. Page keeps at most **50** messages in the DOM.
- Reconnect of the page: every **5 s**, silently. No error, empty-box or "verbinden…" text is ever visible.
- YouTube: live check every **60 s**, only while a Twitch stream session is open (`store.getOpenSession() !== null`). Scope `https://www.googleapis.com/auth/youtube.readonly`, `access_type=offline`, `prompt=consent`, redirect `http://localhost:4790/auth/youtube/callback`.
- `/api/status` adds `youtube: 'not_configured' | 'needs_login' | 'idle' | 'connected' | 'error'` and `chatClients: number`.
- URL params: `size` (px, default 30), `bg` (black background opacity 0–1, default 0).
- Look: font `-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif`; white text; `text-shadow: 2px 2px 5px rgba(0,0,0,0.5)`; `line-height: 1.7`; newest at the bottom; messages never time out.
- Images only from `https://static-cdn.jtvnw.net/` or the app's own `/chat/` path.
- Rollout order: Tasks 1–7 give a working Twitch-only `/chat` that can be merged on its own. YouTube (Tasks 8–12) follows.

## Review Focus

1. **A chat message arriving before badges load or when Helix badges fail** → message shows without badges, never throws. Test in Task 3 (`resolve` before `load`) and Task 2 (resolver returning `null`).
2. **Unicode display names and long/emoji-only messages** → `Naam (login)` only when `name.toLowerCase() !== login`; text wraps; emote-only message still renders. Tests in Task 2 and Task 6.
3. **The chat sink throwing (bad payload, bug)** → credits ingest for the same notification still runs and EventSub stays connected. Test in Task 4.
4. **Page connects while the app restarts / WebSocket drops mid-stream** → existing messages stay, reconnect every 5 s, history on the new `hello` does not duplicate messages already shown (dedupe by `id`). Test in Task 6 (`applyFrame` dedupe).
5. **YouTube refresh token expired after 7 days (Testing mode)** → `needs_login`, one log line, Twitch chat unaffected, no retry storm. Test in Task 9 and Task 11.

---

### Task 1: Chat message model and history hub

**Files:**
- Create: `src/chat/types.ts`
- Create: `src/chat/hub.ts`
- Test: `tests/chat/hub.test.ts`

**Interfaces:**
- Produces (`src/chat/types.ts`):
  ```ts
  export type Platform = 'twitch' | 'youtube';
  export type ChatPart = { kind: 'text'; text: string } | { kind: 'emote'; url: string; alt: string };
  export interface ChatBadge { url: string; title: string }
  export interface ChatMessage {
    id: string;              // platform-prefixed: 'tw:<message_id>' | 'yt:<id>'
    platform: Platform;
    userId: string;
    name: string;            // already 'Naam (login)' when needed
    color: string;           // '#rrggbb'
    badges: ChatBadge[];
    mod: boolean;            // nutty glow
    action: boolean;         // /me → text in name colour
    reply: { name: string; text: string } | null;
    parts: ChatPart[];
    streak: number | null;   // non-null → render as watch-streak line, parts ignored
  }
  export type ChatRemoval =
    | { by: 'id'; id: string }
    | { by: 'user'; platform: Platform; userId: string }
    | { by: 'all'; platform: Platform };
  export type ChatFrame = { type: 'chat'; message: ChatMessage } | { type: 'chatRemove'; removal: ChatRemoval } | { type: 'chatHistory'; messages: ChatMessage[] };
  ```
- Produces (`src/chat/hub.ts`): `class ChatHub { constructor(limit = 50); add(m: ChatMessage): void; remove(r: ChatRemoval): void; history(): ChatMessage[]; subscribe(fn: (f: ChatFrame) => void): () => void }`. `add`/`remove` update the buffer and call every subscriber; a subscriber that throws is skipped, others still get the frame.

- [ ] **Step 1: Write the failing tests** in `tests/chat/hub.test.ts`:
  - `keeps only the last 50`: add 60 → `history().length === 50`, first id is `tw:10`, last `tw:59`.
  - `remove by id / by user / by all-platform`: `all` with `platform: 'twitch'` keeps YouTube messages; `user` removes only that platform+userId.
  - `broadcasts add and remove frames`: subscriber receives `{type:'chat'}` then `{type:'chatRemove'}`; unsubscribe stops delivery.
  - `a throwing subscriber does not block others`.
  - `duplicate id is ignored` (EventSub can redeliver): adding the same id twice → one entry, one frame.
- [ ] **Step 2: Run** `node --test tests/chat/hub.test.ts` → FAIL (module not found).
- [ ] **Step 3: Implement** `types.ts` and `ChatHub` (plain array buffer; nothing persisted).
- [ ] **Step 4: Run** `node --test tests/chat/hub.test.ts` → PASS; `npm run typecheck` → no errors.
- [ ] **Step 5: Commit** `feat(chat): message model and in-memory history hub`.

---

### Task 2: Twitch chat normaliser

**Files:**
- Create: `src/chat/twitch.ts`
- Create fixtures: `tests/fixtures/eventsub/channel.chat.message.emotes.json`, `channel.chat.message.reply.json`, `channel.chat.message.action.json`, `channel.chat.message_delete.json`, `channel.chat.clear_user_messages.json`, `channel.chat.clear.json`, `channel.chat.notification.watch_streak.json` (shape copied from the EventSub Reference; reuse the existing `channel.chat.message.json` and `.shared.json`)
- Test: `tests/chat/twitch.test.ts`

**Interfaces:**
- Consumes: `ChatMessage`, `ChatRemoval` from Task 1.
- Produces:
  ```ts
  export type BadgeResolver = (setId: string, id: string) => ChatBadge | null;
  export type TwitchChatResult = { message: ChatMessage } | { removal: ChatRemoval } | null;
  export function normalizeTwitchChat(type: string, event: unknown, badges: BadgeResolver): TwitchChatResult;
  export function defaultColor(userId: string): string;
  export function emoteUrl(id: string, formats: unknown): string;
  export const TWITCH_CHAT_TYPES: ReadonlySet<string>; // the 5 chat-only types below
  ```

Decisions the tests pin:
- `channel.chat.message` → message. `id = 'tw:' + message_id`. Shared chat (`source_broadcaster_user_id` set and different) is shown like any message.
- Fragments: `text`, `cheermote`, `mention` → `{kind:'text', text: fragment.text}`; `emote` → `{kind:'emote', url: emoteUrl(emote.id, emote.format), alt: fragment.text}`. Unknown fragment type → its `text` as text.
- `emoteUrl`: `https://static-cdn.jtvnw.net/emoticons/v2/${id}/${formats includes 'animated' ? 'animated' : 'static'}/dark/3.0`; `id` must match `/^[A-Za-z0-9_]+$/`, otherwise the fragment becomes text.
- Name: `chatter_user_name`; if `chatter_user_name.toLowerCase() !== chatter_user_login` → `` `${name} (${login})` ``.
- Colour: `color` when it matches `/^#[0-9a-fA-F]{6}$/`, else `defaultColor(chatter_user_id)` = Twitch's classic palette `['#FF0000','#0000FF','#008000','#B22222','#FF7F50','#9ACD32','#FF4500','#2E8B57','#DAA520','#D2691E','#5F9EA0','#1E90FF','#FF69B4','#8A2BE2','#00FF7F']` indexed by a stable hash of the id.
- `/me`: EventSub sends it as text wrapped in `\u0001ACTION …\u0001`. Strip the wrapper from the first/last text fragment, set `action: true`. (Confirm with a real `/me` in Task 7; adjust the fixture if Twitch sends it differently.)
- Badges: each `{set_id, id}` through the resolver; `null` → skipped. `mod = badges.some(b => b.set_id === 'moderator')`.
- Reply: `reply.parent_user_name` + `reply.parent_message_body` → `reply`; Twitch prefixes the body with `@name `—keep it as sent.
- `channel.chat.message_delete` → `{by:'id', id:'tw:'+message_id}`; `channel.chat.clear_user_messages` → `{by:'user', platform:'twitch', userId: target_user_id}`; `channel.chat.clear` → `{by:'all', platform:'twitch'}`.
- `channel.chat.notification`: only the watch-streak notice type → message with `streak: N`, `parts: []`. **Before writing the fixture, read the `channel.chat.notification` section of https://dev.twitch.tv/docs/eventsub/eventsub-reference/ and copy the exact `notice_type` value and the field holding the streak count.** Every other `notice_type` → `null`.
- Missing/invalid required fields, non-object event, unknown type → `null`.

- [ ] **Step 1: Write the fixtures and failing tests** in `tests/chat/twitch.test.ts`: one test per bullet above (plain message, animated vs static emote, emote with bad id → text, cheermote/mention as text, `Naam (login)` with `'ジョン'`/`'john_jp'` and no suffix for `'WesleyNederpel'`/`'wesleynederpel'`, colour fallback is stable and in palette, `/me`, mod flag, resolver returning `null` drops badge, reply, shared message kept, three removals, watch streak `streak === N`, other notice types `null`, broken payloads `null`).
- [ ] **Step 2: Run** `node --test tests/chat/twitch.test.ts` → FAIL.
- [ ] **Step 3: Implement** `src/chat/twitch.ts` (own small `isObj`/`str` helpers like `normalize.ts`; do not modify `normalize.ts`).
- [ ] **Step 4: Run** → PASS; typecheck clean.
- [ ] **Step 5: Commit** `feat(chat): normalise Twitch chat, removals and watch streaks`.

---

### Task 3: Twitch badge cache

**Files:**
- Create: `src/chat/badges.ts`
- Test: `tests/chat/badges.test.ts`

**Interfaces:**
- Consumes: `TwitchAuth` (`accessToken()`, `clientId`, `userId`), `Config.helixUrl`, `Logger`; `ChatBadge`, `BadgeResolver` from Tasks 1–2.
- Produces: `class BadgeCache { constructor(deps: { auth: TwitchAuth; fetch: typeof fetch; log: Logger; helixUrl: string }); load(): Promise<void>; resolve: BadgeResolver }`.

Decisions: `load()` fetches `GET {helixUrl}/chat/badges/global` and `GET {helixUrl}/chat/badges?broadcaster_id={userId}` (headers `authorization: Bearer`, `client-id`); channel badges override global ones with the same `set_id`+`id`. Use `image_url_4x`, `title`. Only `https://static-cdn.jtvnw.net/` URLs are kept. Any failure → one `warn` log (`status` or error name), the cache keeps what it had. `resolve` before `load` → `null`.

- [ ] **Step 1: Failing tests**: resolves global badge; channel overrides global (`subscriber/0`); non-CDN URL dropped; 500 on one call keeps the other set and logs one warn without URL or token; `resolve` before load → `null`; second `load()` replaces data.
- [ ] **Step 2: Run** `node --test tests/chat/badges.test.ts` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(chat): cache Twitch badge images from Helix`.

---

### Task 4: EventSub delivers chat notifications

**Files:**
- Modify: `src/twitch/eventsub.ts` (`SUBSCRIPTIONS`, `EventSubDeps`, `#onNotification`)
- Modify: `tests/twitch/eventsub.test.ts` (the count `7` becomes `11`; new tests)

**Interfaces:**
- Consumes: `TWITCH_CHAT_TYPES` from Task 2.
- Produces: `EventSubDeps.chat?: (type: string, event: unknown) => void`.

Decisions:
- Append four subscriptions, all with condition `{ broadcaster_user_id: id, user_id: id }`, version `'1'`: `channel.chat.message_delete`, `channel.chat.clear_user_messages`, `channel.chat.clear`, `channel.chat.notification`.
- In `#onNotification`: if `type === 'channel.chat.message'` or `TWITCH_CHAT_TYPES.has(type)`, call `chat?.(type, payload.event)` inside its own `try/catch` (error → `log.error('Chat handling failed', { type, error })`). For the four chat-only types return after that (no credits `normalize`, no "ignored" warning). `channel.chat.message` continues to the existing credits path unchanged.
- Refused new subscriptions follow the existing "permanent → skip" rule.

- [ ] **Step 1: Update the count assertions to 11 and write failing tests**: chat sink receives `channel.chat.message` and ingest still gets it; `message_delete` reaches the sink and not ingest, and logs no "ignored"; a sink that throws → ingest still called, one error log without message text, connection stays; 403 on `channel.chat.notification` → other 10 active, status `connected`.
- [ ] **Step 2: Run** `node --test tests/twitch/eventsub.test.ts` → new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `npm test` → all PASS (whole suite: credits behaviour unchanged).
- [ ] **Step 5: Commit** `feat(eventsub): subscribe to chat moderation and notifications for the chat overlay`.

---

### Task 5: Server: chat clients on `/live`, `/chat` route, status

**Files:**
- Modify: `src/status.ts` (add `chatClients: number`; `youtube` comes in Task 11)
- Modify: `src/server/app.ts`
- Modify: `tests/server/app.test.ts`, `tests/twitch/eventsub.test.ts` (status literals gain `chatClients: 0`)

**Interfaces:**
- Consumes: `ChatHub` (Task 1).
- Produces: `AppDeps.chat: ChatHub`.

Decisions:
- `hello` with `role: 'chat'` → `status.chatClients += 1`, send `{type:'chatHistory', messages: chat.history()}` immediately, subscribe this socket to the hub (send each frame as JSON when `ws.readyState === OPEN`); on close unsubscribe and decrement. Overlay hello behaviour unchanged. A socket counts once (first hello wins).
- `/chat` and `/chat/` serve `chat/index.html` (same mechanism as `/overlay`).
- `/api/status` adds `chatClients`.

- [ ] **Step 1: Failing tests**: chat hello → history frame with existing messages, then a live `chat` frame after `hub.add`, then `chatRemove`; `chatClients` 1 → 0 after close; overlay socket receives no chat frames; `/chat` serves `chat/index.html` (setup writes that file); a `/live` upgrade with a foreign Origin still gets 403.
- [ ] **Step 2: Run** `node --test tests/server/app.test.ts` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `npm test` → PASS; `npm run typecheck` clean.
- [ ] **Step 5: Commit** `feat(server): stream chat frames to /chat pages over /live`.

---

### Task 6: The `/chat` page

**Files:**
- Create: `web/chat/index.html`, `web/chat/chat.css`, `web/chat/params.ts`, `web/chat/render.ts`, `web/chat/state.ts`, `web/chat/main.ts`, `web/chat/icons/twitch.svg`, `web/chat/icons/youtube.svg`, `web/chat/icons/yt-owner.svg`, `yt-moderator.svg`, `yt-member.svg`, `yt-verified.svg`
- Modify: `scripts/build-web.ts` (second esbuild entry → `dist/web/chat/main.js`; copy `index.html`, `chat.css`, `icons/`)
- Test: `tests/web/chat-params.test.ts`, `tests/web/chat-render.test.ts`, `tests/web/chat-state.test.ts`

**Interfaces:**
- Consumes: `ChatMessage`, `ChatFrame` types (import type from `src/chat/types.ts`).
- Produces:
  ```ts
  // params.ts
  export function parseParams(search: string): { size: number; bg: number };
  // render.ts — pure, no DOM
  export type Node = { tag: string; className?: string; text?: string; attrs?: Record<string, string>; style?: Record<string, string>; children?: Node[] };
  export function renderMessage(m: ChatMessage): Node;
  export function safeImageUrl(url: string): string | null;
  // state.ts — pure
  export function applyFrame(list: ChatMessage[], frame: ChatFrame, limit = 50): ChatMessage[];
  ```

Decisions:
- `parseParams`: `size` integer clamped to 10–120 (default 30); `bg` number clamped to 0–1 (default 0); garbage → defaults.
- `renderMessage` produces: optional reply line (`div.reply`, small, `name: text`), then one `div.msg` containing: platform icon `img` (`/chat/icons/twitch.svg` or `youtube.svg`), badge `img`s, `span.name` (colour via `style.color`, class `mod` when `mod`), `span.colon` `": "`, then parts (`span` text / `img.emote`). `action` → message spans get the name colour. `streak !== null` → `div.msg.streak` with `strong` name, text ` kijkt al `, `strong` N, text ` streams op rij!`.
- `safeImageUrl` accepts only `https://static-cdn.jtvnw.net/…` and `/chat/icons/…`; anything else → image omitted.
- `main.ts` builds DOM from `Node` with `document.createElement` + `textContent` only (no `innerHTML` anywhere in `web/chat/`). Sets CSS vars `--size` and `--bg`. WebSocket `ws://127.0.0.1:4790/live` (same host as the page), sends `{type:'hello',role:'chat'}`, reconnects every 5000 ms, never shows a status text. Renders `applyFrame` result by keyed diff (append new, remove missing).
- `applyFrame`: `chatHistory` merges by id (no duplicates, keeps order, existing ones stay); `chat` appends unless id exists; `chatRemove` filters; result trimmed to the last `limit`.
- CSS: values from Global Constraints; emotes/badges/icons `height: 1.2em` (scale with `--size`), vertical-align middle; mod glow and YouTube role colours copied from nutty's `https://widgets.nutty.gg/multichat-overlay/style.css` (values only); list anchored at the bottom (`display:flex; flex-direction:column; justify-content:flex-end; height:100vh; overflow:hidden`); body background `rgba(0,0,0,var(--bg))`.
- Icons: small own SVGs (simple shapes in brand colours; no copied artwork from nutty).

- [ ] **Step 1: Failing tests**: params defaults/clamping/garbage; render of plain, emote, badge, `/me`, mod, reply, streak (exact Dutch text), and a message whose text is `<img src=x onerror=alert(1)>` stays a `text` node; `safeImageUrl` rejects `javascript:`, `http://static-cdn.jtvnw.net`, `https://evil.example`; `applyFrame` dedupe on history after reconnect, limit 50, removals.
- [ ] **Step 2: Run** `node --test tests/web/chat-*.test.ts` → FAIL.
- [ ] **Step 3: Implement** the pure modules, then `main.ts`, HTML, CSS, icons, build script.
- [ ] **Step 4: Run** `npm test`, `npm run typecheck`, `npm run build:web` → PASS, and `dist/web/chat/index.html`, `main.js`, `chat.css`, `icons/*.svg` exist. `grep -rn innerHTML web/chat` → no hits.
- [ ] **Step 5: Commit** `feat(chat): /chat overlay page`.

---

### Task 7: Wire Twitch chat in `main.ts` and check with real chat (Twitch milestone)

**Files:**
- Modify: `src/main.ts`

**Interfaces:**
- Consumes: `ChatHub`, `normalizeTwitchChat`, `BadgeCache`, `EventSubDeps.chat`, `AppDeps.chat`.

Decisions: create `hub = new ChatHub()` and `badges = new BadgeCache(...)`; pass `chat: (type, event) => { const r = normalizeTwitchChat(type, event, badges.resolve); if (!r) return; 'message' in r ? hub.add(r.message) : hub.remove(r.removal); }` to `EventSubClient`; pass `chat: hub` to `createApp`. Call `badges.load()` (errors already logged inside) after `startup` when `auth.state === 'ok'`, and from `onTwitchLogin` / `auth.onRecovered`. `status` literal gains `chatClients: 0`.

- [ ] **Step 1: Implement and run** `npm test`, `npm run typecheck`, `npm run build:web` → all PASS.
- [ ] **Step 2: Start the app** on the branch (stop the supervised instance first) and open `http://127.0.0.1:4790/chat?size=32` in the built-in browser next to the nutty source.
- [ ] **Step 3: Manual check with Wesley in real Twitch chat**: plain message, emote, animated emote, `/me`, a reply, message delete, a timeout (messages of that user disappear), `/clear`. Check `/api/status` shows `chatClients ≥ 1`. Check the log has no chat text. Watch for a watch-streak notice; if none comes, note it as unverified.
- [ ] **Step 4: Fix anything found** (use superpowers:systematic-debugging), re-run tests.
- [ ] **Step 5: Commit** `feat: Twitch chat overlay wired into the app`. → **Twitch-only `/chat` is mergeable here.** Ask Wesley whether to merge now (spec §7) before starting YouTube; OBS sources (spec §4 table) are added by Wesley, or by Claude via obs-websocket only after his explicit OK; nutty sources hidden, not deleted.

---

### Task 8: YouTube secrets, config and setup script

**Files:**
- Modify: `src/twitch/secrets.ts` (make `SecretStore` generic: `class SecretStore<T = TwitchSecrets>`; `load(): Promise<T | null>`, `save(s: T)`; Twitch call sites unchanged)
- Modify: `src/config.ts` (`youtubeSecretsPath: join(dataDir,'youtube.bin')`, `googleOauthUrl: 'https://accounts.google.com/o/oauth2/v2/auth'`, `googleTokenUrl: 'https://oauth2.googleapis.com/token'`, `youtubeApiUrl: env.YOUTUBE_API_URL || 'https://www.googleapis.com/youtube/v3'`)
- Create: `src/youtube/secrets.ts` (`interface YouTubeSecrets { clientId: string; clientSecret: string; refreshToken?: string; channelTitle?: string }`, `saveYouTubeSetup(store, clientId, clientSecret, warn)` — same rules as `saveSetupSecrets`)
- Create: `scripts/setup-youtube.ts`; Modify: `package.json` (`"setup:youtube": "node scripts/setup-youtube.ts"`)
- Test: `tests/youtube/secrets.test.ts`, `tests/twitch/secrets.test.ts` still green

- [ ] **Step 1: Failing tests**: `saveYouTubeSetup` keeps `refreshToken` only when client ID unchanged; unreadable file → warn + overwrite; config paths.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement** (setup script mirrors `setup-twitch.ts`: Client ID visible, secret hidden; final line points to `http://localhost:4790/auth/youtube`). **Step 4: Run** `npm test` → PASS.
- [ ] **Step 5: Commit** `feat(youtube): encrypted settings file and setup script`.
- [ ] **Step 6: Give Wesley the step-by-step guide** to run `npm run setup:youtube` and where to copy the Client ID/secret from in Google Cloud Console (standing preference).

---

### Task 9: YouTube OAuth

**Files:**
- Create: `src/youtube/auth.ts`
- Modify: `src/server/app.ts` (`/auth/youtube`, `/auth/youtube/callback`; `AppDeps.youtubeAuth?`, `AppDeps.onYouTubeLogin?`)
- Test: `tests/youtube/auth.test.ts`, `tests/server/app.test.ts`

**Interfaces:**
- Produces:
  ```ts
  export type YouTubeAuthState = 'not_configured' | 'needs_login' | 'ok' | 'error';
  export class YouTubeAuth {
    constructor(deps: { secrets: SecretStore<YouTubeSecrets>; fetch: typeof fetch; log: Logger; config: Config; now?: () => Date });
    state: YouTubeAuthState;
    init(): Promise<YouTubeAuthState>;
    loginUrl(): string;   // throws AuthError when not configured
    handleCallback(params: URLSearchParams): Promise<{ ok: true; channel: string } | { ok: false; reason: string }>;
    accessToken(): Promise<string>; // refreshes when < 60 s left; throws when not ok
  }
  ```

Decisions: same `state` CSRF pattern as `TwitchAuth` (32 random bytes, 10 min TTL, single use). Token exchange `POST googleTokenUrl` (`grant_type=authorization_code`). Channel title via `GET {youtubeApiUrl}/channels?part=snippet&mine=true`. Refresh with `grant_type=refresh_token`; response `400 invalid_grant` → state `needs_login`, one `error` log "YouTube login expired; open /auth/youtube to log in again", refresh token removed from the file. Network error → `error` (transient). Access token kept in memory only; refresh token + channel title persisted. Callback page (Dutch): `YouTube gekoppeld als <kanaal>` / `Koppelen mislukt`. `/auth/youtube` when not configured → 400 page "Voer eerst npm run setup:youtube uit".

- [ ] **Step 1: Failing tests**: login URL has the exact scope, `access_type=offline`, `prompt=consent`, redirect; unknown/expired/reused state rejected; successful exchange persists refresh token and returns channel; `invalid_grant` → `needs_login` and log contains no token; routes return the Dutch pages and escape the channel name.
- [ ] **Step 2–4: Run → FAIL, implement, run `npm test` → PASS.**
- [ ] **Step 5: Commit** `feat(youtube): OAuth login and token refresh`.

---

### Task 10: YouTube message normaliser

**Files:**
- Create: `src/youtube/normalize.ts`
- Test: `tests/youtube/normalize.test.ts` (fixtures under `tests/fixtures/youtube/` copied from the `liveChatMessages` resource docs)

**Interfaces:**
- Produces: `normalizeYouTubeItem(item: unknown): { message: ChatMessage } | { removal: ChatRemoval } | null`.

Decisions: `snippet.type === 'textMessageEvent'` → message: `id 'yt:'+item.id`, `userId = authorDetails.channelId`, `name = authorDetails.displayName`, `parts = [{kind:'text', text: snippet.displayMessage}]`, badges from `isChatOwner`/`isChatModerator`/`isChatSponsor`/`isVerified` → `/chat/icons/yt-owner.svg` etc. with Dutch titles, `mod = isChatModerator`, colour by role with nutty's YouTube colours (owner > moderator > member > default; values taken in Task 6). `messageDeletedEvent` → `{by:'id', id:'yt:'+snippet.messageDeletedDetails.deletedMessageId}`; `userBannedEvent` → `{by:'user', platform:'youtube', userId: snippet.userBannedDetails.bannedUserDetails.channelId}`. All other types (Super Chat, stickers, memberships…) → `null`.

- [ ] **Step 1–5:** failing tests per type (+ HTML in `displayMessage` stays text, missing fields → `null`), run → FAIL, implement, run → PASS, commit `feat(youtube): normalise live chat messages`.

---

### Task 11: YouTube live chat reader and wiring

**Files:**
- Create: `src/youtube/stream.ts` (HTTP transport)
- Create: `src/youtube/chat.ts`
- Modify: `src/status.ts` (`youtube` field), `src/server/app.ts` (`/api/status`), `src/main.ts`
- Test: `tests/youtube/chat.test.ts`, `tests/server/app.test.ts`

**Interfaces:**
- Produces:
  ```ts
  // stream.ts
  export interface YtPage { items: unknown[]; nextPageToken: string | null }
  export class QuotaExceeded extends Error {}
  export class PermanentYtError extends Error {}  // 400/403/404 other than quota
  export type OpenStream = (a: { liveChatId: string; pageToken: string | null; token: string; signal: AbortSignal }) => AsyncIterable<YtPage>;
  export function httpOpenStream(fetchFn: typeof fetch, apiUrl: string): OpenStream;
  // chat.ts
  export class YouTubeChat {
    constructor(deps: { auth: YouTubeAuth; status: AppStatus; log: Logger; hub: ChatHub; isLive: () => boolean; fetch: typeof fetch; openStream: OpenStream; apiUrl: string; now?: () => Date; setTimer?: typeof setTimeout; clearTimer?: typeof clearTimeout });
    start(): void; stop(): void;
  }
  ```

Decisions:
- **Transport first:** read https://developers.google.com/youtube/v3/live/docs/liveChatMessages/streamList and https://developers.google.com/youtube/v3/determine_quota_cost. Implement `httpOpenStream` over its REST/HTTP form (parse each streamed response as a `YtPage`). If streamList is only reachable over gRPC (would need a new dependency), stop and ask Wesley; the fallback is `liveChatMessages.list` polling at `max(pollingIntervalMillis, 10000)` ms behind the same `OpenStream` type (≈5 400 units per 3-hour stream).
- Loop: every 60 s, if `auth.state` is `ok`/`error` and `isLive()`, and no stream is open: `GET {apiUrl}/liveBroadcasts?part=snippet&broadcastStatus=active&broadcastType=all` (never add `mine=true`: Google allows exactly one of mine/broadcastStatus/id and answers 400 otherwise; `broadcastStatus` already scopes to the authorised channel, and `broadcastType=all` includes persistent "stream now" broadcasts) → first item's `snippet.liveChatId`; none → status `idle`. With an id: open the stream; status `connected`. On the **first** page of a new `liveChatId` without page token, drop its items (old messages); after that pass each item through `normalizeYouTubeItem` into the hub. Keep `nextPageToken`; stream ends → reopen after 2 s with that token; network error → backoff 5 s doubling to 60 s. `isLive()` false → close stream, status `idle`, forget the chat id.
- `QuotaExceeded` → one `error` log, status `error`, no calls until the local date changes (checked on each tick) or restart. `PermanentYtError` → same handling without the date reset (restart only). Auth `needs_login` → status `needs_login`, stop calling.
- Status values: no `youtube.bin` → `not_configured`; mapping otherwise as above.
- `main.ts`: `isLive = () => store.getOpenSession() !== null`; start after `startup` (YouTube init failure never affects Twitch); `onYouTubeLogin` → `youtubeChat.start()`; `stop()` in `shutdown`.

- [ ] **Step 1: Failing tests** (fake `openStream` and `fetch`, fake timers): no polling while not live; finds chat id and connects; first page skipped, later pages delivered; reconnect uses last `nextPageToken`; deleted/banned events remove; quota → `error`, no more calls the same day, resumes next day; `needs_login` → no calls; Twitch session closes → stream aborted, `idle`; no chat text in any log line; `/api/status` shows `youtube` and `chatClients`.
- [ ] **Step 2–4: Run → FAIL, implement, run `npm test`, `npm run typecheck`, `npm run build:web` → PASS.**
- [ ] **Step 5: Commit** `feat(youtube): live chat reader feeding the chat overlay`.

---

### Task 12: Verify, document, roll out

- [ ] **Step 1:** superpowers:verification-before-completion: `npm test`, `npm run typecheck`, `npm run build:web` with output shown.
- [ ] **Step 2:** Wesley logs in at `http://localhost:4790/auth/youtube` (step-by-step guide; note the open Google test-user error from the design session). `/api/status` → `youtube: 'idle'` when not live.
- [ ] **Step 3:** Update `README.md` (setup:youtube, `/chat` URLs and OBS table from spec §4, 7-day re-login in Testing mode).
- [ ] **Step 4:** superpowers:finishing-a-development-branch → merge to `main` after Wesley's OK; restart the supervised app.
- [ ] **Step 5:** Document in Obsidian with the `project-docs` skill (log note + main-note status: Fase 7 done; open: YouTube chat first checked live on 2026-11-19, watch streak verified or not, nutty sources still hidden).
