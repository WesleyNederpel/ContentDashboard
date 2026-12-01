"""Tests for the speaker / snap wiring in render.main (--dry output, write_ass options) and prep's listing.

    python -m unittest tests.test_render_plan -v

Runs render.main for real on a tiny generated clip; transcribe, speakers.identify and the voice checks are
replaced by fakes (no Whisper, no speaker model).
"""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import prep  # noqa: E402
import render  # noqa: E402
import speakers  # noqa: E402
import voice  # noqa: E402
from captions import caption_words, chunk  # noqa: E402
from common import FFMPEG  # noqa: E402


def word(start, end, w):
    return {"start": start, "end": end, "word": w}


def segment(*words):
    return {"start": words[0]["start"], "end": words[-1]["end"], "text": " ".join(x["word"] for x in words),
            "words": list(words)}


TRANSCRIPT = {"segments": [
    segment(word(1.0, 1.3, "Holy"), word(1.35, 1.7, "shit")),
    segment(word(4.0, 4.4, "wacht"), word(4.45, 4.9, "even.")),
    segment(word(6.0, 6.2, "Ja")),
    segment(word(7.0, 7.4, "echt")),
]}


def line(start, end, text, speaker, sure=True):
    return {"start": start, "end": end, "text": text, "speaker": speaker, "sure": sure, "score": 0.8}


LINES = [line(1.0, 1.7, "Holy shit", "pixelpaul42"), line(4.0, 4.9, "wacht even.", "unknown-1"),
         line(6.0, 6.2, "Ja", "unknown-1", sure=False), line(7.0, 7.4, "echt", "unknown-1")]


class Wiring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls._tmp.name).resolve()  # the long path: a CI runner's temp is an 8.3 short name (RUNNER~1)
        cls.clip = cls.dir / "clip.mp4"
        cls.silent = cls.dir / "silent.mp4"
        base = [FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=320x180:d=9:r=30"]
        subprocess.run(base + ["-f", "lavfi", "-i", "sine=d=9", "-shortest", "-pix_fmt", "yuv420p",
                               str(cls.clip)], check=True)
        subprocess.run(base + ["-pix_fmt", "yuv420p", str(cls.silent)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def plan(self, *segs, **extra):
        return {"name": "t", "hook": "Hoi", "outro": False, "segments": [
            {"src": str(self.clip), "layout": "full", **s} for s in segs], **extra}

    def run_main(self, plan, *argv, known=True, available=True, lines=LINES, transcript=TRANSCRIPT,
                 patches=()):
        """Run render.main on `plan`; returns (stdout, mocks). `known`: saved voices exist."""
        path = self.dir / "plan.json"
        path.write_text(json.dumps(plan), encoding="utf-8")
        mocks = {}
        out = io.StringIO()
        with contextlib.ExitStack() as stack:
            mocks["transcribe"] = stack.enter_context(mock.patch.object(render, "transcribe",
                                                                        return_value=transcript))
            mocks["identify"] = stack.enter_context(mock.patch.object(speakers, "identify",
                                                                      return_value=lines))
            stack.enter_context(mock.patch.object(speakers, "load_friends", return_value={
                "pixelpaul42": {"name": "pixelpaul42", "colour": "#2F8CFF"}}))
            stack.enter_context(mock.patch.object(speakers, "voices",
                                                  return_value={"pixelpaul42": [1.0]} if known else {}))
            stack.enter_context(mock.patch.object(voice, "available", return_value=available))
            for target, name, value in patches:
                mocks[name] = stack.enter_context(mock.patch.object(target, name, **value))
            stack.enter_context(mock.patch.object(sys, "argv", ["render.py", str(path), *argv]))
            stack.enter_context(contextlib.redirect_stdout(out))
            render.main()
        return out.getvalue(), mocks

    def dry(self, plan, **kw):
        return self.run_main(plan, "--dry", **kw)

    # --- speakers in the cut plan ---------------------------------------------------------------

    def test_dry_shows_speaker_per_chunk(self):
        text, m = self.dry(self.plan({"start": 0.5, "end": 7.8, "snap": False}))
        self.assertIn("[pixelpaul42] Holy shit", text)
        self.assertIn("[unknown-1] wacht even.", text)
        self.assertIn("[unknown-1?] Ja", text)  # nearest-line guess is marked with ?
        self.assertIn("[unknown-1] echt", text)
        m["identify"].assert_called_once()
        self.assertEqual(m["identify"].call_args.args[0], Path(self.clip).resolve())

    def test_chunk_without_speaker_has_no_prefix(self):
        text, _ = self.dry(self.plan({"start": 0.5, "end": 7.8, "snap": False}), lines=LINES[1:2])
        self.assertIn("captions: Holy shit | [unknown-1] wacht even. | Ja | echt", text)

    def test_dry_shows_snaps_and_unknown_hint(self):
        text, _ = self.dry(self.plan({"start": 3.7, "end": 8.0}))
        self.assertIn("SNAP  seg 1 start 3.70 -> 3.95", text)
        src = str(self.clip)
        self.assertIn(f'VOICE  unknown-1 (2 lines, first at 00:04.00): save with speakers.py enroll <name> '
                      f'"{src}" --lines 4.0 7.0', text)  # every sure line, not only the first

    def test_unknown_hint_ignores_voices_outside_the_plan(self):
        text, _ = self.dry(self.plan({"start": 0.5, "end": 2.5, "snap": False}))
        self.assertNotIn("VOICE", text)

    def test_unknown_hint_counts_only_sure_lines_and_singular(self):
        text, _ = self.dry(self.plan({"start": 5.5, "end": 7.8, "snap": False}))
        self.assertIn("unknown-1 (1 line, first at 00:07.00)", text)

    def test_override_matching_no_line_warns(self):
        seg = {"start": 0.5, "end": 7.8, "snap": False, "speakers": {"4.0": "pixelpaul42", "5.0": "x"}}
        text, _ = self.dry(self.plan(seg))
        self.assertIn("WARNING: segment 1 speakers override at 5.0 matches no line", text)
        self.assertNotIn("override at 4.0", text)
        self.assertIn("[pixelpaul42] wacht even.", text)

    def test_override_to_known_name_is_not_an_unknown_voice(self):
        seg = {"start": 3.9, "end": 4.95, "snap": False, "speakers": {"4.0": "pixelpaul42"}}
        text, _ = self.dry(self.plan(seg))
        self.assertNotIn("VOICE", text)

    # --- snapping and the events placed in output time ------------------------------------------

    def two_segs(self, second_start=6.7, **seg2):
        """Seg 1 3.7-5.8 (-> 3.95-5.95, 2.1 s -> 2.0 s), seg 2 starts at the cut (output 2.1 -> 2.0)."""
        return [{"start": 3.7, "end": 5.8}, {"start": second_start, "end": 8.0, **seg2}]

    def events(self, plan, **kw):
        """(sfx, overlays, text) as print_plan received them."""
        text, m = self.dry(plan, patches=[(render, "print_plan", {"wraps": render.print_plan})], **kw)
        a = m["print_plan"].call_args.args
        return a[4], a[6], text

    def test_top_level_sfx_on_the_cut_stays_on_it_when_the_start_snaps_later(self):
        plan = self.plan(*self.two_segs(6.7), sfx=[{"file": "sfx/x.mp3", "at": 2.1}],
                         overlays=[{"file": "overlays/x.mov", "at": 2.1}])
        sfx, overlays, text = self.events(plan, known=False)
        self.assertIn("seg 2 start 6.70 -> 6.95", text)
        self.assertAlmostEqual(sfx[0]["out"], 2.0, places=3)  # the cut moved from 2.1 to 2.0
        self.assertAlmostEqual(overlays[0]["out"], 2.0, places=3)

    def test_top_level_sfx_on_the_cut_stays_on_it_when_the_start_snaps_earlier(self):
        plan = self.plan(*self.two_segs(7.05), sfx=[{"file": "sfx/x.mp3", "at": 2.1}])
        sfx, _, text = self.events(plan, known=False)
        self.assertIn("seg 2 start 7.05 -> 6.95", text)
        self.assertAlmostEqual(sfx[0]["out"], 2.0, places=3)

    def test_top_level_sfx_inside_a_segment_keeps_its_source_moment(self):
        plan = self.plan(*self.two_segs(), sfx=[{"file": "sfx/x.mp3", "at": 1.0}])
        sfx, _, _ = self.events(plan, known=False)
        self.assertAlmostEqual(sfx[0]["out"], 0.75, places=3)  # source 4.7, the segment now starts at 3.95

    def test_top_level_sfx_in_a_removed_stretch_moves_to_the_nearest_kept_point(self):
        plan = self.plan(*self.two_segs(), sfx=[{"file": "sfx/x.mp3", "at": 0.1}])  # source 3.8 < new start 3.95
        sfx, _, _ = self.events(plan, known=False)
        self.assertAlmostEqual(sfx[0]["out"], 0.0, places=3)

    def test_hook_dur_follows_the_cut(self):
        call = self.render_args(self.plan(*self.two_segs(), hook_dur=2.1), known=False)
        self.assertAlmostEqual(call.args[4]["hook_dur"], 2.0, places=3)

    def test_segment_sfx_pushed_outside_its_segment_warns(self):
        seg2 = {"sfx": [{"file": "sfx/x.mp3", "at": 6.8}, {"file": "sfx/y.mp3", "at": 7.2}]}
        _, _, text = self.events(self.plan(*self.two_segs(**seg2)), known=False)  # seg 2 now starts at 6.95
        self.assertIn("WARNING: seg 2 sfx/x.mp3 at 6.80s is outside the segment after snapping (6.95-8.00)", text)
        self.assertNotIn("sfx/y.mp3 at", text.split("Total:")[1])

    def test_segment_overlay_pushed_outside_its_segment_warns(self):
        seg2 = {"overlays": [{"file": "overlays/x.mov", "at": 6.8}]}
        _, _, text = self.events(self.plan(*self.two_segs(**seg2)), known=False)
        self.assertIn("WARNING: seg 2 overlays/x.mov at 6.80s is outside the segment after snapping", text)

    def test_no_snaps_leave_events_exactly_as_they_were(self):
        segs = [{"start": 3.95, "end": 5.95}, {"start": 6.95, "end": 8.0}]  # already on cut points
        plan = self.plan(*segs, sfx=[{"file": "sfx/x.mp3", "at": 1.23}], overlays=[{"file": "o.mov", "at": 0.7}])
        sfx, overlays, text = self.events(plan, known=False)
        self.assertNotIn("SNAP", text)
        self.assertEqual([e["out"] for e in sfx], [1.23])
        self.assertEqual([o["out"] for o in overlays], [0.7])
        self.assertNotIn("after snapping", text)

    def test_snap_false_leaves_events_exactly_as_they_were(self):
        plan = self.plan(*self.two_segs(), sfx=[{"file": "sfx/x.mp3", "at": 2.1}], snap=False)
        sfx, _, text = self.events(plan, known=False)
        self.assertEqual([e["out"] for e in sfx], [2.1])
        self.assertNotIn("SNAP", text)

    def test_hook_time_formats_without_the_rounding_bug(self):
        out = io.StringIO()
        u = {"name": "unknown-1", "src": "inbox/a.mp4", "count": 1, "first": 59.96, "starts": [59.96]}
        timeline = [{"i": 0, "src": "inbox/a.mp4", "path": self.clip, "info": {"has_audio": True},
                     "seg": {"layout": "full"}, "start": 0, "end": 1, "offset": 0, "dur": 1}]
        with contextlib.redirect_stdout(out):
            render.print_plan({"name": "t"}, timeline, 1.0, [], [], [], [], None, [], [u])
        self.assertIn("first at 00:59.96", out.getvalue())
        self.assertNotIn("0:60", out.getvalue())

    def test_unknown_voices_collects_every_sure_line_sorted(self):
        timeline, _ = render.build_timeline(self.plan({"start": 0.5, "end": 8.0, "snap": False}))
        found = {render.rel(self.clip): LINES + [line(5.0, 5.5, "hm", "unknown-1")]}
        (u,) = render.unknown_voices(timeline, found)
        self.assertEqual(u["starts"], [4.0, 5.0, 7.0])
        self.assertEqual(u["first"], 4.0)

    # --- friend POV -----------------------------------------------------------------------------

    FRIEND_ROW = {"name": "pixelpaul42", "colour": "#2F8CFF", "facecam": "1500,40,400,300",
                  "gameplay": "0,0,1920,1080"}

    def friend_clip(self):
        f = self.dir / "friend.mp4"
        if not f.exists():
            subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=640x360:d=30:r=30",
                            "-f", "lavfi", "-i", "sine=f=300:d=30", "-shortest", "-pix_fmt", "yuv420p", str(f)],
                           check=True)
        return f

    def pov_result(self, audio="mine", segments=None, warnings=()):
        f = str(self.friend_clip())
        segs = {0: {"friend": "pixelpaul42", "path": f, "offset": 2.0, "audio": audio}} if segments is None else segments
        return {"friends": {"pixelpaul42": {"vod": "4001", "path": f, "offset": 2.0}}, "segments": segs,
                "lines": ["POV   pixelpaul42  VOD 4001 at 1:53:45  offset 2.00 s  confidence 9.1  two voices"],
                "warnings": list(warnings)}

    def pov_patches(self, result, row=FRIEND_ROW):
        return [(render.povlib, "prepare", {"return_value": result}),
                (speakers, "load_friends", {"return_value": {"pixelpaul42": dict(row)}}),
                (render, "print_plan", {"wraps": render.print_plan})]

    def test_no_pov_dry_unchanged(self):
        plan = self.plan({"start": 0.5, "end": 7.8, "snap": False})
        with mock.patch.object(render.povlib, "_keys", side_effect=AssertionError("no keys read")):
            text, _ = self.dry(plan, known=False)
        self.assertEqual(text, self.legacy_dry(plan))
        self.assertNotIn("POV", text)

    def pov_timeline(self, audio="mine"):
        plan = self.plan({"start": 0.5, "end": 3.0}, {"start": 3.0, "end": 6.0})
        timeline, total = render.build_timeline(plan)
        f = self.friend_clip()
        timeline[1]["pov"] = {"friend": "pixelpaul42", "path": f, "info": render.probe(f), "offset": 2.0,
                              "audio": audio, "layout": render.friend_layout(self.FRIEND_ROW)}
        return plan, timeline, total

    def test_pov_segment_uses_friend_input(self):
        plan, timeline, total = self.pov_timeline()
        overlays = [{"file": "overlays/x.png", "out": 1.0, "dur": 1.0}]
        inputs, graph = render.build_graph(plan, timeline, total, self.dir / "c.ass", [], overlays)
        self.assertEqual(inputs[:18], ["-ss", "0.500", "-t", "2.500", "-i", timeline[0]["path"],
                                       "-ss", "3.000", "-t", "3.000", "-i", timeline[1]["path"],
                                       "-ss", "5.000", "-t", "3.000", "-i", self.friend_clip()])
        self.assertIn("[2:v]setpts=PTS-STARTPTS", graph)
        self.assertIn("vstack", graph)                 # the friend's stacked layout
        self.assertNotIn("[1:v]", graph)               # my footage of that segment is not shown
        self.assertIn("[3:v]scale=600", graph)         # the overlay comes after the friend's input
        self.assertIn("[1:a]asetpts", graph)           # my audio by default

    def test_pov_audio_default_mine_and_pov_option(self):
        plan, timeline, total = self.pov_timeline(audio="pov")
        _inputs, graph = render.build_graph(plan, timeline, total, self.dir / "c.ass", [], [])
        self.assertIn("[2:a]asetpts", graph)
        self.assertNotIn("[1:a]", graph)
        self.assertIn("[0:a]asetpts", graph)

    def test_dry_shows_pov_lines_and_warnings(self):
        plan = self.plan({"start": 0.5, "end": 3.0, "pov": "pixelpaul42"}, {"start": 3.0, "end": 6.0},
                         clip_url="ClipMine")
        result = self.pov_result(warnings=["POV pixelpaul42: synced on one voice only: may be off by the Discord "
                                           "delay (~0.1-0.3 s)"])
        text, m = self.dry(plan, patches=self.pov_patches(result))
        self.assertIn("\n      POV pixelpaul42 (my audio, offset 2.00 s)\n", text)
        self.assertIn("POV   pixelpaul42  VOD 4001 at 1:53:45", text)
        self.assertIn("WARNING: POV pixelpaul42: synced on one voice only", text)
        self.assertLess(text.index("POV   pixelpaul42"), text.index("Total:"))
        args = m["prepare"].call_args
        self.assertEqual(args.args[1], {str(self.clip): LINES})   # the speakers found, after snapping
        text, _ = self.dry(plan, patches=self.pov_patches(self.pov_result(audio="pov")))
        self.assertIn("      POV pixelpaul42 (their audio, offset 2.00 s)", text)

    def test_missing_friend_layout_stops_after_cut_plan(self):
        plan = self.plan({"start": 0.5, "end": 3.0, "pov": "pixelpaul42"}, clip_url="ClipMine")
        row = {"name": "pixelpaul42", "colour": "#2F8CFF"}
        with self.assertRaises(SystemExit) as e:
            self.dry(plan, patches=self.pov_patches(self.pov_result(), row=row))
        self.assertIn("pixelpaul42 has no stacked layout in notes/friends.md", str(e.exception))
        self.assertIn("--grid --friend pixelpaul42", str(e.exception))

    def test_fallback_segment_renders_my_footage(self):
        plan = self.plan({"start": 0.5, "end": 3.0, "pov": "pixelpaul42"}, clip_url="ClipMine")
        result = self.pov_result(segments={}, warnings=["POV pixelpaul42: VOD 4001 is gone or sub-only; "
                                                        "segment 1 uses my footage"])
        text, m = self.dry(plan, patches=self.pov_patches(result))
        timeline = m["print_plan"].call_args.args[1]
        self.assertNotIn("pov", timeline[0])
        self.assertNotIn("      POV pixelpaul42 (", text)
        self.assertIn("WARNING: POV pixelpaul42: VOD 4001 is gone or sub-only; segment 1 uses my footage", text)

    # --- nothing set up -------------------------------------------------------------------------

    def legacy_dry(self, plan):
        """What render.main printed before speakers and snapping: transcripts, captions, print_plan."""
        plan = {**plan, "name": render.slug(plan["name"])}
        timeline, total = render.build_timeline(plan)
        sfx, zooms, overlays = render.collect_events(plan, timeline)
        words = caption_words(plan, timeline, {t["src"]: TRANSCRIPT for t in timeline})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            render.print_plan(plan, timeline, total, chunk(words), sfx, zooms, overlays, None)
        return out.getvalue()

    def test_no_voices_dry_unchanged(self):
        plan = self.plan({"start": 0.5, "end": 7.8, "snap": False})
        text, m = self.dry(plan, known=False)
        m["identify"].assert_not_called()
        self.assertEqual(text, self.legacy_dry(plan))
        self.assertNotIn("[", text.split("captions:")[1])

    def test_no_model_dry_unchanged(self):
        plan = self.plan({"start": 0.5, "end": 7.8, "snap": False})
        text, m = self.dry(plan, available=False)  # voices saved, speaker model missing
        m["identify"].assert_not_called()
        self.assertEqual(text, self.legacy_dry(plan))

    def test_plan_level_snap_false_dry_unchanged(self):
        plan = self.plan({"start": 3.7, "end": 7.8}, snap=False)
        text, _ = self.dry(plan, known=False)
        self.assertEqual(text, self.legacy_dry(plan))

    def test_snap_runs_without_voices(self):
        text, _ = self.dry(self.plan({"start": 3.7, "end": 7.8}), known=False)
        self.assertIn("SNAP  seg 1 start 3.70 -> 3.95", text)

    def test_snap_warning_is_listed_with_warnings(self):
        text, _ = self.dry(self.plan({"start": 1.2, "end": 7.8}), known=False)  # 1.2 is inside "Holy"
        self.assertIn("WARNING: seg 1 start 1.20 is inside 'Holy'", text)
        self.assertGreater(text.index("WARNING: seg 1 start"), text.index("Total:"))

    # --- what gets transcribed -----------------------------------------------------------------

    def test_snapping_transcribes_even_with_captions_off(self):
        _, m = self.dry(self.plan({"start": 0.5, "end": 7.8}, captions=False), known=False)
        m["transcribe"].assert_called_once_with(render.rel(self.clip), "nl")

    def test_captions_false_shows_no_captions_but_still_snaps(self):
        text, m = self.dry(self.plan({"start": 3.7, "end": 7.8}, captions=False))
        m["transcribe"].assert_called_once()
        self.assertNotIn("captions:", text)
        self.assertIn("SNAP  seg 1 start 3.70 -> 3.95", text)

    def test_captions_false_writes_no_caption_words(self):
        call = self.render_args(self.plan({"start": 3.7, "end": 7.8}, captions=False))
        self.assertEqual(call.args[1], [])

    def test_nothing_transcribed_when_captions_and_snap_are_off(self):
        _, m = self.dry(self.plan({"start": 0.5, "end": 7.8, "snap": False}, captions=False), known=False)
        m["transcribe"].assert_not_called()

    def test_tease_words_and_silent_sources_are_not_transcribed(self):
        segs = [{"start": 0.5, "end": 2.0, "tease": True},
                {"start": 2.0, "end": 3.0, "words": [[2.0, 2.5, "Hallo"]]},
                {"start": 3.0, "end": 4.0, "src": str(self.silent)}]
        _, m = self.dry(self.plan(*segs), known=False)
        m["transcribe"].assert_not_called()

    def test_one_transcript_per_source(self):
        segs = [{"start": 0.5, "end": 2.5}, {"start": 3.9, "end": 7.8}]
        _, m = self.dry(self.plan(*segs), known=False)
        m["transcribe"].assert_called_once()

    def test_sources_are_normalised_once(self):
        plan = self.plan({"start": 0.5, "end": 2.5}, {"start": 3.9, "end": 7.8,
                                                         "src": str(self.clip).replace("\\", "/")})
        render.normalize_sources(plan)
        keys = {s["src"] for s in plan["segments"]}
        self.assertEqual(keys, {render.rel(render.resolve(str(self.clip)))})

    def test_differently_spelled_outro_src_finds_its_clip(self):
        spelled = str(self.dir / "sub" / ".." / "clip.mp4")
        plan = self.plan({"start": 0.5, "end": 7.8, "snap": False}, outro={"src": spelled, "at": 8.0})
        text, _ = self.dry(plan, known=False)
        self.assertIn("OUT  ", text)

    def test_jump_cut_in_one_file_with_two_spellings_snaps_together(self):
        segs = [{"start": 0.5, "end": 3.9}, {"start": 3.95, "end": 7.8,
                                               "src": str(self.clip).replace("\\", "/")}]
        text, _ = self.dry(self.plan(*segs), known=False)
        self.assertIn("seg 1 end 3.90 -> 3.95", text)  # the cut point; seg 2 starts there already
        self.assertNotIn("WARNING: seg 2", text)

    # --- rendering ------------------------------------------------------------------------------

    def render_args(self, plan, **kw):
        """Run main without --dry with the heavy steps replaced; returns the opts given to write_ass."""
        patches = [(render, "write_ass", {}), (render, "build_graph", {"return_value": ([], "g")}),
                   (render, "render_master", {}), (render, "next_output", {"return_value": self.dir / "o.mp4"}),
                   (render, "export", {"return_value": {"width": 1080, "height": 1920, "fps": 30,
                                                        "duration": 5.0, "lufs": -14, "peak": -1}}),
                   (render, "temp_dir", {"return_value": self.dir})]
        _, m = self.run_main(plan, "--no-log", patches=patches, **kw)
        return m["write_ass"].call_args

    def test_write_ass_gets_speaker_colours_and_speaker_words(self):
        call = self.render_args(self.plan({"start": 0.5, "end": 7.8, "snap": False}))
        words, opts = call.args[1], call.args[4]
        self.assertEqual(opts["speaker_colors"], {"pixelpaul42": "#2F8CFF"})
        self.assertEqual(opts["name"], "t")  # still the plan's own options
        self.assertEqual([w.get("speaker") for w in words if w["word"] in ("Holy", "wacht")],
                         ["pixelpaul42", "unknown-1"])

    def test_write_ass_without_voices_has_no_speakers(self):
        call = self.render_args(self.plan({"start": 0.5, "end": 7.8, "snap": False}), known=False)
        words, opts = call.args[1], call.args[4]
        self.assertEqual(opts["speaker_colors"], {})
        self.assertFalse(any("speaker" in w for w in words))

    def test_snapped_edges_reach_the_timeline(self):
        call = self.render_args(self.plan({"start": 3.7, "end": 7.8}), known=False)
        self.assertEqual([w["word"] for w in call.args[1]][:1], ["wacht"])  # words from 3.95 on
        self.assertAlmostEqual(call.args[1][0]["start"], 4.0 - 3.95, places=3)


class PrepListing(unittest.TestCase):
    TR = {"segments": [{"start": 1.0, "end": 3.0, "text": "Holy shit chat", "words": []}]}

    def test_plain_listing_without_speakers(self):
        self.assertEqual(prep.transcript_events(self.TR), [(1.0, "[00:01.00 - 00:03.00] Holy shit chat")])
        self.assertEqual(prep.transcript_events(self.TR, []), prep.transcript_events(self.TR))

    def test_speaker_after_the_timestamp(self):
        events = prep.transcript_events(self.TR, [line(1.0, 2.0, "Holy shit", "pixelpaul42"),
                                                  line(2.5, 3.0, "chat", "unknown-1", sure=False)])
        self.assertEqual(events, [(1.0, "[00:01.00 - 00:02.00] (pixelpaul42) Holy shit"),
                                  (2.5, "[00:02.50 - 00:03.00] (unknown-1?) chat")])

    def test_known_voices_needs_voices_and_model(self):
        with mock.patch.object(speakers, "load_friends", return_value={"a": {}}), \
                mock.patch.object(speakers, "voices", return_value={"a": [1.0]}):
            with mock.patch.object(voice, "available", return_value=True):
                self.assertEqual(prep.known_voices(), {"a": [1.0]})
            with mock.patch.object(voice, "available", return_value=False):
                self.assertEqual(prep.known_voices(), {})
        with mock.patch.object(speakers, "load_friends", return_value={}), \
                mock.patch.object(speakers, "voices", return_value={}), \
                mock.patch.object(voice, "available", return_value=True):
            self.assertEqual(prep.known_voices(), {})


class PostLines(unittest.TestCase):
    def test_dry_prints_post_and_warns_without_tag(self):
        lines = render.post_lines({"post": {"caption": "Quad kwijt #wesleynederpel #gtav", "game": "GTA V",
                                            "title": "Waar is mijn quad?"}})
        self.assertIn("POST  caption: Quad kwijt #wesleynederpel #gtav", lines)
        self.assertIn("POST  title: Waar is mijn quad? | game: GTA V", lines)
        self.assertFalse([x for x in lines if x.startswith("WARNING")])
        lines = render.post_lines({"post": {"caption": "Quad kwijt"}})
        self.assertIn("WARNING: post: the caption has no #wesleynederpel", lines)
        self.assertIn("WARNING: post: no game (the queue adds the game hashtag from it)", lines)

    def test_dry_prints_platform_captions_and_warns_on_an_unknown_platform(self):
        lines = render.post_lines({"post": {"caption": "Quad kwijt #wesleynederpel", "game": "GTA V",
                                            "captions": {"tiktok": "POV: quad weg", "insta": "x"}}})
        self.assertIn("POST  tiktok caption: POV: quad weg", lines)
        self.assertIn("WARNING: post: captions.insta is no platform (tiktok, youtube, instagram)", lines)

    def test_no_post_block(self):
        self.assertEqual(render.post_lines({}), ["WARNING: post: no post block: the queue falls back to the hook"])


if __name__ == "__main__":
    unittest.main()
