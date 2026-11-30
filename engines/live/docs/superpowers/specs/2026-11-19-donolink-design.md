# DonoLink-donaties in de credits (design)

Date: 2026-11-19. Status: approved by Wesley. Roadmap: Fase 5.

## Why
Wesley takes donations through DonoLink (account set up 2026-11-18, the DonoLink `Alertbox` is already in OBS). The credits are there to thank everyone who supported the stream, and donors are missing. The credits side is already built: the section `donations` (`TOP 3 DONATEURS`, off by default) and its ranking in `src/domain/snapshot.ts` (net amount = `amount - refundedCents`, anonymous donors grouped, totals <= 0 dropped, euro formatting). What is missing is getting the donations from DonoLink into the `events` table.

## Goals
- Donations made through DonoLink during a session end up in the credits as `TOP 3 DONATEURS`, e.g. `1. GebruikerA — € 25,00`.
- Wesley sets everything up in the panel: paste the API key, see whether it works, turn the section on in the Credits tab.
- Refunds made before the credits start are taken into account.
- Test credits and the preview show fake donors, so the section can be tried without real donations.

## Non-goals
- Filling in missed Twitch subs, gift subs or Bits from DonoLink's copy of them (`/activity` also holds those). Possible later.
- OAuth login with DonoLink (a personal API key is simpler for a local tool).
- Showing donations live in the chat overlay or a ticker (Wesley does tickers in DonoLink itself).
- Converting other currencies.

## Anti-goals
- A slow or broken DonoLink must never delay or break the credits or the Twitch part: then the app uses what it already has, or leaves the section out.
- The API key must never appear in logs, in the panel (beyond its prefix), in API responses or in the database.

## Constraints
- DonoLink API 1.4.0, base `https://donolink.nl/api/v1`, REST polling only (no webhooks, no CORS: only the local app can call it). Auth header `Authorization: Bearer dl_live_...`. Needed scopes: `activity:read`, `donations:read`. Limit 120 requests per minute; `429` comes with `Retry-After`.
- `GET /me`: username, scopes, key expiry.
- `GET /activity?type=donation&order=asc&since=<iso>&until=<iso>&limit=100&cursor=<c>` returns `{ data[], pagination{ has_more, next_cursor } }`. `since`/`until` filter on `recorded_at` (UTC). Item: `id` (`don_...`), `type`, `platform`, `occurred_at`, `recorded_at`, `actor.name` (may be `null`), `message`, `value` (cents), `unit`, `currency`, `refunded_amount_cents`.
- The overlay waits up to 3 s for `GET /api/credits`; the followers fetch already has a 1.5 s budget there.
- Panel copy in Dutch, no em or en dash.

## Approaches
- **A. Poll during the session, refresh once at credits start** (chosen by Wesley): every 15 s while a real session is open, fetch new donations and store them. At credits start, fetch the session's donations once more within the same 1.5 s budget, in parallel with the followers, to catch last-minute donations and refunds. If that refresh fails, the stored donations are used. Donations are stored as they come in, so a DonoLink outage at the very end costs nothing.
- B. Only fetch at credits start (like the followers): less code, but if DonoLink is slow or down at that moment the section is empty.
- C. Key entry through a terminal script (`npm run setup:donolink`, like Twitch and YouTube) instead of the panel: matches the existing pattern, but Wesley wants to do all settings in the panel.

## Design
- **Key storage:** new file `donolink.bin` in the data dir (next to `secrets.bin` and `youtube.bin`), encrypted with the existing DPAPI `SecretStore`. Holds the key and the last `/me` result (username, scopes, expiry). The database never holds the key.
- **Panel, Status tab:** a new row **DonoLink** with a status light, below YouTube.
  - No key: grey, `Niet ingesteld`, a password field `API-sleutel` and a button `Opslaan`, plus a short hint where to make the key (https://donolink.nl/dashboard/settings, scopes `activity:read` and `donations:read`).
  - Key saved and valid: green, `Gekoppeld als <naam>`, `Sleutel dl_live_abcd… verloopt op <datum>`, button `Verwijderen`. From 14 days before expiry: orange, `Sleutel verloopt over N dagen`.
  - Missing scope: red, `Sleutel mist rechten: donations:read`.
  - Rejected key (401/403): red, `Sleutel ongeldig of verlopen`.
  - DonoLink unreachable or errors: red, `DonoLink niet bereikbaar`; the app keeps retrying.
  - Saving checks the key right away with `GET /me`; a key that fails is not stored and the panel shows why.
- **Endpoints:** `POST /api/donolink/key` (body `{ key }`) and `DELETE /api/donolink/key`, both behind the existing write check (Origin and Host). `/api/status` gets `donolink` (state) and `donolinkInfo` (name, key prefix, expiry, missing scopes), never the key.
- **Donations outside a session (my call, same as Twitch):** a donation is a paid event, so it goes through `SessionManager.sessionForPaid` exactly like a Twitch sub or cheer: it lands in the open session, or opens an `implicit` session that is promoted when the stream goes online. A donation a few minutes before going live therefore counts for that stream. Because of this the poller runs whenever a valid key is stored, not only while a session is open.
- **Polling:** every 15 s fetch `/activity?type=donation&order=asc&since=<watermark>` following `next_cursor` until `has_more` is false. The watermark is the latest `recorded_at` seen (kept in the `state` table, so a restart resumes there); on first use, and again whenever a new key is linked, it is set to that moment, so old donations from before the koppeling are never imported. On `429` wait `Retry-After`; on other errors back off (15 s doubling to at most 2 min) and set the status to error. Re-check `/me` once per hour for expiry and scopes. About 4 requests per minute.
- **Refunds while polling (my call):** once per minute (every 4th tick) the poller also re-reads the whole window of the open session (`since` = session start, no `until`) and updates `refunded_cents` on stored donations. Still far under the 120/min limit.
- **Storing:** each donation becomes an event: `source 'donolink'`, `external_id` = `id`, `type 'donation'`, `amount` = `value`, `refunded_cents` = `refunded_amount_cents ?? 0`, `currency`, `occurred_at`, raw JSON with the message removed (keep it out of the database; my call). Named donor: `user_id` = `donolink:<lowercased name>`, `user_login` = lowercased name, `user_name` = `actor.name`, because `store.events()` only builds a user when `user_id` is set. Anonymous donor (`actor.name` null or empty): all three null. Two donors who type the same name are counted as one person; that matches the existing case-insensitive grouping in `snapshot.ts` and is intended. A donation already stored gets its `refunded_cents` updated (new store method) instead of being ignored. Only `currency = EUR` is stored; others are logged once per id (without name or amount) and skipped.
- **Which timestamp counts (my call):** the session is chosen by `occurred_at` at the moment the donation is first stored (through `sessionForPaid`). Queries filter on `recorded_at`, so they never use `until`: a donation confirmed a little after the session closed is still fetched, and it belongs to the session that was open (or opens an implicit one) when it is stored.
- **Old donations (30-minute rule, decided 2026-11-22):** a new donation whose `occurred_at` is more than 30 minutes (`IMPLICIT_PROMOTE_MS`) before the open session's start, or, with no session open, more than 30 minutes before now, is backlog from while the app was off. It is marked seen (so it is never fetched as new again) but stored in no session and opens no implicit session. Donations from before the app ran, or from periods it was off, therefore never reach the credits; a donation up to 30 minutes before going live still counts for that stream.
- **Credits start:** when the `donations` section is on and a key is stored, run one poll (new donations plus the session window for refunds) within a 1.5 s budget, in parallel with the followers fetch so the total wait does not grow. On timeout or error, log one warning and use what is stored.
- **Gegevens tab (my call):** no new summary fields. Donations show up there through the stored snapshot, like every other section, when the section is on.
- **Test credits and preview:** the test data gets fake donors (about 4, including an anonymous one, a refunded one and a long name); test credits never call DonoLink.
- **Turning it on:** the section stays off by default; Wesley turns it on in the Credits tab like any other section. The Credits tab shows a small note on the `Donateurs (DonoLink)` section when no key is stored: `Werkt pas na het koppelen van DonoLink (Status).`

## Left to the builder
- Module layout (a `src/donolink/` folder with client, secrets and poller is expected), with injectable `fetch`, clock and timers as in `src/twitch/followers.ts`.
- How the poller reads the open session each tick (asking the store is fine).
- Tests: paging with cursor, dedup, refund update, non-EUR skipped, anonymous donor, `429` with `Retry-After`, the 1.5 s budget at credits start, the key never in logs or `/api/status`, saving a bad key stores nothing.
- Things only a real key can show, to check with Wesley after the build: what an anonymous donation and a full refund look like, and whether a DonoLink test alert shows up in `/activity` (if so, filter it out).
