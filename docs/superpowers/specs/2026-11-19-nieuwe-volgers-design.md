# Nieuwe volgers in de credits (design)

Date: 2026-11-19. Status: approved by Wesley (with the section placed after Actiefste chatters).

## Why
After the first real use of the credits (2026-11-19), Wesley missed the new followers of that stream. The credits are there to thank everyone who supported the stream, and a follow is the most common form of support.

## Goals
- A section "Nieuwe volgers" that lists **every** viewer who followed during the session.
- It behaves like the other sections in the panel: turn it on or off, move it, edit its title.
- It is part of the stored snapshot, so the Gegevens tab shows it too.

## Non-goals
- Follower counts in the Gegevens session line or on the Status tab.
- Showing follows live in the chat overlay or in a ticker.
- Recovering the followers of the 2026-11-19 stream.

## Anti-goals
- A slow or broken Twitch API must never delay or break the credits: then the section is simply left out.
- Missing the new permission must never stop the existing Twitch connection (chat, Subs, Bits) in the middle of a stream.

## Approaches
- **A. Ask Twitch when the credits start** (chosen by Wesley): `GET /helix/channels/followers` with the `followed_at` time. It catches follows while the app was down; someone who unfollows and refollows shows once, and someone who unfollowed doesn't show at all. Little new code.
- B. Record `channel.follow` live via EventSub: no dependence on Twitch at credits start, but it misses follows while the app is down and needs a new event type, a migration and unfollow handling.
- C. Both: most complete, about twice the work for little gain.

## Design
- **Twitch call:** `GET https://api.twitch.tv/helix/channels/followers?broadcaster_id=<own id>&first=100`, paging with `after` while the oldest item on the page is still inside the session. Keep followers with `followed_at` >= session start (and <= session end for a closed session). At most 10 pages (1000 followers). Overall time budget **1.5 s** (the overlay waits up to 3 s for `/api/credits`); on a timeout, an error or no token, the section is left out and one warning is logged without names.
- **Permission:** the scope `moderator:read:followers` is added to the login request, but as an **optional** scope: an existing token without it stays valid, so Twitch keeps working. Until Wesley re-links, the section is left out, and the Status tab shows under Twitch: `Opnieuw koppelen nodig voor Nieuwe volgers.` After one "Opnieuw koppelen" it works.
- **Section:** new key `followers`, default title `NIEUWE VOLGERS`, on by default, and placed **after Actiefste chatters and before Nieuwste Subs** (Wesley's choice). Existing saved settings get it inserted right after `chatters` too (or first, if `chatters` is missing), not appended at the end; other missing keys keep the existing append rule. It shows **all** followers, so the panel has no number field for this section, and the stored `limit` is ignored for it. Rows: display name only, **newest follower first** (my call, same as Subs). The usual exclusions (bots plus "Extra uitgesloten accounts") apply.
- **Snapshot:** the fetched followers are part of the payload that is stored at credits start, so Gegevens shows them later without a new Twitch call.
- **Test credits and preview:** the test data gets a handful of fake followers (including a long name and an emoji name); test credits never call Twitch.
- **Copy:** Dutch, no em or en dash, the panel label is `Nieuwe volgers`.

## Left to the builder
- Where the fetch lives (a small `src/twitch/followers.ts` with an injectable `fetch` and clock is expected) and how `GET /api/credits` awaits it before `buildCredits`.
- Paging details and how the time budget is enforced (AbortController).
- Tests: paging stops at the session start, the time budget, a missing scope, exclusions, ordering, and that `GET /api/credits` still answers when Twitch fails.
