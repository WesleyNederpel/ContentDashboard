"""Instagram Trial Reels of stream clips: which clips go out as a Trial Reel straight away (the first version of a
clip in a configured game, e.g. GTA 6, with no feedback yet), and posting them.

Since 2026-11-27 (the user's rule) every clip goes to Review; a GTA clip is posted as a Trial Reel at the same time,
while it is in Review for feedback, so the version for TikTok and YouTube can be fine-tuned. Approving it in Review
queues TikTok and YouTube only (Instagram `skipped`, "Instagram decides (Trial Reel)"). Nothing here approves,
judges or waits: Instagram's own setting (SS_PERFORMANCE) decides whether a Trial Reel reaches the feed.

clip["trial"]: pending -> uploading -> live (with "version": the version that went out, for the learning
table), or failed (with "error"). Approve links the Trial Reel to the video in data/posts.json (jobs.queue_video);
one that goes live after Approve is linked here. A pending trial goes out while the clip is
still open in Review (preview, feedback, rendering), never once it is approved or rejected (an approved clip's
Instagram then goes out as a Trial Reel from the posting queue). A failed upload leaves the clip where it is in
Review. Older clips may carry `promoted` / `ended` from the removed 72 h judging, or the state `trial` (held out
of Review by the old rule): those go to Review. Runs in the scheduled posting run (postqueue.run, processor PC
only), a different process from the dashboard: every change is made on a freshly loaded stream state.
"""
import common
import time
from pathlib import Path

import postqueue
import streams

STUCK = 3600            # s: an upload still `uploading` after this was interrupted (the run crashed)
HANDLED = ("done", "rejected", "trial ended")   # fetch.HANDLED: approved or rejected, never posted from here


def eligible(clip, plan, settings):
    """True for a clip with exactly one version, no feedback and no trial yet, whose plan's post game is in
    settings["games"] (case-insensitive). Never raises on a plan without a post block or game."""
    if not isinstance(clip, dict) or "trial" in clip:
        return False
    if len(clip.get("versions") or []) != 1 or clip.get("feedback"):
        return False
    post = plan.get("post") if isinstance(plan, dict) else None
    game = str(post.get("game") or "").strip().lower() if isinstance(post, dict) else ""
    games = {str(g).strip().lower() for g in (settings or {}).get("games") or []}
    return bool(game) and game in games


# --- the real connectors (tests pass fakes) ---------------------------------------------------------------------
def _upload(path, caption, trial=False):
    import credentials
    from platforms import instagram_upload
    return instagram_upload.upload(credentials.get("instagram"), path, caption, trial=trial)


# --- state changes ----------------------------------------------------------------------------------------------
def _change(streams_dir, vod, cid, change):
    """Reload the stream state, apply change(clip) to the fresh clip and save it at once (the dashboard may have
    changed it meanwhile). False when the clip is gone."""
    state = streams.load(vod, streams_dir)
    clip = ((state or {}).get("clips") or {}).get(cid)
    if not isinstance(clip, dict):
        return False
    change(clip)
    streams.save(state, streams_dir)
    return True


def _fail(streams_dir, vod, cid, error, **kept):
    """The upload failed: trial `failed` with the error (plus `kept` fields, e.g. the id of a video that did get
    posted). The clip stays where it is in Review (an old `trial` clip goes to Review)."""
    def change(clip):
        clip["trial"] = {"state": "failed", "error": error, **kept}
        if clip.get("state") == "trial":
            clip["state"] = "preview"
    _change(streams_dir, vod, cid, change)
    return f"trial: {cid} upload failed, to Review: {error}"


def _hook(state, cid):
    for m in state.get("moments") or []:
        if isinstance(m, dict) and m.get("id") == cid:
            return str(m.get("hook") or "").replace("*", "").strip()
    return ""


def _post(state, cid, clip, previews_dir, plans_dir, now, upload, streams_dir, data_dir=None):
    """Upload the clip's preview as a Trial Reel. (line, tried): tried is False when nothing was sent (the
    preview is on the other PC, or the clip was approved / rejected meanwhile)."""
    vod = state["vod"]
    version = next((v for v in reversed(clip.get("versions") or []) if isinstance(v, dict)), None)
    if version is None:
        return _fail(streams_dir, vod, cid, "the clip has no preview"), False
    if str(version.get("pc") or "").upper() != streams.this_pc():
        return None, False   # made on the other PC: wait until it is the processor again
    path = Path(previews_dir) / Path(str(version.get("file") or "")).name
    if not version.get("file") or not postqueue.file_ready(path):
        return _fail(streams_dir, vod, cid, f"the preview {path.name} is not on this PC"), False
    plan = {}
    if version.get("plan"):
        import jobs
        plan = jobs.read_plan(Path(plans_dir) / Path(str(version["plan"])).name)
    post = plan.get("post") if isinstance(plan.get("post"), dict) else {}
    cap = postqueue.caption_for(post, _hook(state, cid))
    if cap["check_caption"]:   # a Trial Reel is public: never the hook (postqueue's check_caption rule)
        why = "no caption in the plan" if not post.get("caption") else "the caption needs a check (copies the hook)"
        return _fail(streams_dir, vod, cid, why), False
    caption = postqueue.caption_of(cap, "instagram")

    started = []

    def mark(c):
        if c.get("state") not in HANDLED and (c.get("trial") or {}).get("state", "pending") == "pending":
            c["trial"] = {"state": "uploading", "at": postqueue.iso(postqueue._ts_dt(now()))}
            started.append(True)
    _change(streams_dir, vod, cid, mark)
    if not started:
        return None, False
    try:   # the slow part: no state is held while it runs
        result = upload(path, caption, trial=True)
    except Exception as e:
        from platforms.instagram_upload import TrialLocked
        if isinstance(e, TrialLocked):   # Meta refuses Trial Reels for now: the clip waits, it is not at fault
            _change(streams_dir, vod, cid, lambda c: c.update(trial={"state": "pending"}))
            return f"trial: {cid} waits: {e}", True
        return _fail(streams_dir, vod, cid, str(e) or type(e).__name__), True
    postqueue._mark_instagram(data_dir, now())   # it is on Instagram now, whatever it turned out to be: the 2 h gap
    if result.get("trial_ok") is False:   # Instagram posted it as a normal Reel: keep its id/url, send the clip to Review
        return _fail(streams_dir, vod, cid, "came out as a normal Reel", id=result.get("id"),
                     url=result.get("url", "")), True
    live = {"state": "live", "id": result.get("id"), "url": result.get("url", ""),
            "posted_at": postqueue.iso(postqueue._ts_dt(now())), "version": version.get("v")}
    approved = []

    def went_live(c):
        c.update(trial=live)   # the Review state stays as it is
        if c.get("state") == "done" and c.get("output"):
            approved.append(Path(str(c["output"])).stem)
    _change(streams_dir, vod, cid, went_live)
    if approved and live["id"]:   # approved during the upload: its Approve could not link the post yet
        import statsstore
        statsstore.link(approved[0], "instagram", live["id"], live["url"],
                        statsstore.DATA if data_dir is None else Path(data_dir), auto=True)
    return f"trial: {cid} live as a Trial Reel {live['url']}", True


def run(streams_dir=None, previews_dir=None, data_dir=None, now=time.time, upload=None, plans_dir=None):
    """One pass over every clip with a trial: at most one upload. Log lines `trial: <cid> ...`; an error with one
    clip is a line, never raised. While the Trial Reel batch (postqueue) is on, paused or not, nothing is uploaded
    here (the clips wait, in Review)."""
    common.require_home("trial reels")   # home PC only
    streams_dir = Path(streams_dir) if streams_dir is not None else streams.DIR
    if previews_dir is None:
        from common import TEMP
        previews_dir = TEMP / "previews"
    if plans_dir is None:
        import jobs
        plans_dir = jobs.plans_dir()
    upload = upload or _upload
    q = postqueue.load(data_dir)
    batch_on = bool(q["trial_batch"]["on"])
    lines, uploaded, held = [], False, []
    last = q.get("instagram_last_at")
    gap_hold = ((bool(last) and now() < postqueue.parse(last).timestamp() + postqueue.MIN_GAP)   # 2 h between posts
                or postqueue.is_night(postqueue._ts_dt(now())))                                  # and none at night
    for state in streams.all_streams(streams_dir):
        clips = state.get("clips") if isinstance(state.get("clips"), dict) else {}
        for cid, clip in sorted(clips.items()):
            if not isinstance(clip, dict) or not isinstance(clip.get("trial"), dict):
                continue
            trial = clip["trial"]
            try:
                if clip.get("state") == "trial":   # held out of Review by the old rule (before 2026-11-27)
                    _change(streams_dir, state["vod"], cid,
                            lambda c: c.update(state="preview") if c.get("state") == "trial" else None)
                    lines.append(f"trial: {cid} to Review")
                    clip = {**clip, "state": "preview"}
                step = trial.get("state", "pending")
                if step == "pending" and clip.get("state") in HANDLED:
                    continue   # approved or rejected before it went out
                if step == "pending" and batch_on:
                    held.append(cid)
                elif step == "pending" and gap_hold:
                    pass   # an Instagram post went out less than MIN_GAP ago: the clip waits for the next run
                elif step == "pending" and not uploaded:
                    line, uploaded = _post(state, cid, clip, previews_dir, plans_dir, now, upload, streams_dir,
                                           data_dir)
                    lines += [line] if line else []
                elif step == "uploading":
                    started = postqueue.parse(trial.get("at")).timestamp() if trial.get("at") else 0
                    if now() - started > STUCK:
                        lines.append(_fail(streams_dir, state["vod"], cid,
                                           "the upload was interrupted; check Instagram before posting it again"))
            except Exception as e:   # one bad clip never stops the others
                lines.append(f"trial: {cid} {type(e).__name__}: {e}")
    if held:
        lines.append(f"trial: {', '.join(held)} wait{'s' if len(held) == 1 else ''}: the Trial Reel batch is on")
    return lines
