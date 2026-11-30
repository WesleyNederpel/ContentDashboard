"""Suggest which video a platform post is: posted on/after the video's date, soon after, with caption
words that overlap the hook, note name and segment notes."""
import datetime
import re

from dashdata import segments
import statsstore
from statsstore import latest_by_post, linked_post_ids

THRESHOLD = 0.2
DATE_WINDOW = 14  # days after the render a post still gets date points (and may still auto-link)
LENGTH_TOLERANCE = 1.0  # seconds between a post's length and the video's for an automatic link

# Dutch + English function words (>= 3 chars, as `_words` returns them). Not used by the scoring above;
# moments.comparables drops them so spoken filler ("het", "niet", "the", "you") cannot make a match.
# Seeded from vodsignals._STOPWORDS (copied, not imported: vodsignals pulls in numpy).
STOPWORDS = frozenset("""
een het wat dat die dit deze dus maar want ook nog niet wel geen naar voor met van uit ben bent heb heeft
hebben zijn was waren word wordt worden kan kun moet mijn jouw haar onze hier daar even gewoon echt zeg ging
gaat gaan dan toen weer veel meer heel zeer alles alle nou jij wij ons mij hem hun zich waar wie hoe welke
elke iets niets nooit altijd misschien eigenlijk zoals omdat terwijl toch zou zouden kunnen willen wil wilt
doen doet deed komt komen kwam weet weten als bij door over onder tot zonder tegen heeft jullie jou
the and you for are not but all any can had has her him his how its our out she was who why yes yet
this that with have from they what your just like then than them there here were will would could should
about into also very when where which while because really going gonna been being does doing his their
get got let see say said one two now too off
""".split())


def _words(text):
    return {w for w in re.findall(r"[a-z0-9à-ÿ]+", (text or "").lower().replace("#", " ")) if len(w) >= 3}


def _video_words(video):
    notes = " ".join(str(s.get("note") or "") for s in segments(video.get("plan")))
    return _words(" ".join((video.get("hook", ""), video.get("name", "").replace("-", " "), notes)))


def _date(s):
    try:
        return datetime.date.fromisoformat((s or "")[:10])
    except ValueError:
        return None


def score(post, video):
    posted, made = _date(post.get("posted_at")), _date(video.get("date"))
    if not posted or not made or posted < made:
        return 0.0
    date_score = max(0.0, 1 - (posted - made).days / DATE_WINDOW)
    a, b = _words(post.get("caption")), _video_words(video)
    word_score = len(a & b) / len(a | b) if a | b else 0.0
    return 0.6 * date_score + 0.4 * word_score


def suggest(post, videos):
    best = max(((score(post, v), v["name"]) for v in videos), default=(0.0, None))
    return {"video": best[1], "score": round(best[0], 3)} if best[0] >= THRESHOLD else None


def unlinked(rows, links):
    """Latest row of every post that is neither linked to a video nor ignored."""
    done = linked_post_ids(links)
    latest = latest_by_post(rows)
    return sorted((r for key, r in latest.items() if key not in done), key=lambda r: r.get("posted_at", ""),
                  reverse=True)


def _fits(post, video, links):
    length, made, posted = video.get("duration"), _date(video.get("date")), _date(post.get("posted_at"))
    if not isinstance(length, (int, float)) or not made or not posted:
        return False
    return 0 <= (posted - made).days <= DATE_WINDOW and abs(post["duration"] - length) <= LENGTH_TOLERANCE


def auto_match(post, videos, links):
    """The one video this post must be (length within 1 s, posted 0-14 days after it), else None. Caption words
    only break a tie between fitting videos; they never link alone."""
    if not isinstance(post.get("duration"), (int, float)):
        return None
    key = (post.get("platform"), post.get("post_id"))
    if key in linked_post_ids(links) or ":".join(key) in links.get("_no_auto", []):
        return None
    fits = [v for v in videos if _fits(post, v, links)]
    if any((links.get(v.get("name")) or {}).get(post.get("platform")) for v in fits):
        return None   # a fitting video already has a post there: a repost or a duplicate, so I decide
    if len(fits) == 1:
        return fits[0]["name"]
    words = _words(post.get("caption"))
    overlap = sorted(((len(words & _video_words(v)), v["name"]) for v in fits), reverse=True)
    if len(overlap) > 1 and overlap[0][0] > 0 and overlap[0][0] > overlap[1][0]:
        return overlap[0][1]
    return None


def auto_link_all(data_dir=statsstore.DATA, videos=None):
    """Link every unlinked post that fits exactly one video (after each stats refresh).
    -> [(video, platform, post_id)] of the links it made."""
    if videos is None:
        from dashdata import list_videos
        videos = list_videos()
    made = []
    links = statsstore.load_links(data_dir, strict=True)   # never write over a posts.json it could not read
    for row in unlinked(statsstore.read_rows(data_dir), links):
        name = auto_match(row, videos, links)
        if name:
            statsstore.link(name, row["platform"], row["post_id"], row.get("url", ""), data_dir, auto=True)
            made.append((name, row["platform"], row["post_id"]))
            links = statsstore.load_links(data_dir, strict=True)
    return made
