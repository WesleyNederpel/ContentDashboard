# Screens: which old page each one replaced

The app's window (`ui/`) has eight screens. Each replaces a page of the two old web UIs; the engines behind them are unchanged.

| New screen | Replaces | Old address |
|---|---|---|
| Home | no old page (new status board: live, engines, Claude, Discord, review, posts, setup) | none |
| Live | the live panel | `http://127.0.0.1:4790/paneel` (live engine) |
| Review | the Review tab | `http://localhost:8765/#review` (`engines/clip/dashboard/app.js`) |
| Activity | the Activity tab (streams, inbox, processor switch) | `http://localhost:8765/#activity` |
| Videos & Posting | the Videos tab, including the posting queue | `http://localhost:8765/#videos` |
| Stats | the Stats tab | `http://localhost:8765/#stats` |
| Library | the Library tab (SFX, overlays, music) | `http://localhost:8765/#library` |
| Settings | the Settings tab (keys, Discord, ClipEditor folder) | `http://localhost:8765/#settings` |

## Fallback

The old pages are not removed. Both engines still serve them, so they stay reachable as a fallback through Phase 4 (open the address in a browser). The app itself no longer links to them: `tests/ui/no-old-pages.test.ts` fails if `ui/` contains `paneel` or a link to the `localhost:8765` page root. Media and API URLs on port 8765 are fine (`clipMediaUrl`).
