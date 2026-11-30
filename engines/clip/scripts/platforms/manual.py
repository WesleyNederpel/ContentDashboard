"""Numbers typed in by hand or imported from a platform's CSV export (the fallback when there's no API)."""
import csv
import io

from platforms.base import Post, as_int


def entry(platform, post_id, url, views, likes, comments, shares, posted_at=""):
    return Post(platform, str(post_id or url), url, "", posted_at, as_int(views), as_int(likes),
                as_int(comments), as_int(shares), source="manual")


def parse_csv(text, mapping, platform):
    """mapping: our field (post_id, url, caption, posted_at, views, likes, comments, shares, saves) -> CSV header."""
    sample = text[:2000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    posts = []
    for row in csv.DictReader(io.StringIO(text), dialect=dialect):
        get = lambda field: (row.get(mapping[field], "") or "").strip() if field in mapping else ""  # noqa: E731
        url = get("url")
        post_id = get("post_id") or url
        if not post_id:
            continue
        posts.append(Post(platform, post_id, url, get("caption"), get("posted_at"), as_int(get("views")),
                          as_int(get("likes")), as_int(get("comments")), as_int(get("shares")),
                          as_int(get("saves")), source="manual"))
    return posts
