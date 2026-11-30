"""announce.py: plan validation, voice timeline, mapping plan anchors to output time, the cut plan.

    python -m unittest tests.test_announce -v

Timelines are built from dicts with a fake ffprobe (announce.probe is patched), so nothing is decoded.
"""
import io
import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import announce  # noqa: E402
import common  # noqa: E402
from common import temp_dir  # noqa: E402

REC_A, REC_B = "inbox/rec-a.mp4", "inbox/rec-b.mp4"
INFOS = {  # fake probe results by file name
    "rec-a.mp4": {"duration": 60.0, "has_audio": True, "has_video": True, "width": 1080, "height": 1920,
                  "fps": 30.0, "vertical": True, "pix_fmt": "yuv420p", "alpha": False},
    "rec-b.mp4": {"duration": 30.0, "has_audio": True, "has_video": True, "width": 1920, "height": 1080,
                  "fps": 30.0, "vertical": False, "pix_fmt": "yuv420p", "alpha": False},
    "trailer.mp4": {"duration": 20.0, "has_audio": True, "has_video": True, "width": 1080, "height": 1920,
                    "fps": 30.0, "vertical": True, "pix_fmt": "yuv420p", "alpha": False},
    "logo.mov": {"duration": 4.8, "has_audio": False, "has_video": True, "width": 1920, "height": 1080,
                 "fps": 30.0, "vertical": False, "pix_fmt": "argb", "alpha": True},
    "pop.mp3": {"duration": 20.0, "has_audio": True, "has_video": True, "width": 1080, "height": 1920,
                "fps": 30.0, "vertical": True, "pix_fmt": "yuv420p", "alpha": False},  # stands in for a tail clip that exists
    "flat.mp4": {"duration": 5.0, "has_audio": False, "has_video": True, "width": 1920, "height": 1080,
                 "fps": 30.0, "vertical": False, "pix_fmt": "yuv420p", "alpha": False},
    "logo.png": {"duration": None, "has_audio": False, "has_video": True, "width": 1920, "height": 1080,
                 "fps": 25.0, "vertical": False, "pix_fmt": "rgba", "alpha": True},
}


def fake_probe(path):
    return dict(INFOS[Path(path).name])


def make_plan(**extra):
    plan = {"name": "t", "type": "announcement",
            "voice": [{"id": "intro", "src": REC_A, "start": 10.0, "end": 14.0},
                      {"id": "pickup", "src": REC_B, "start": 20.0, "end": 25.5}]}
    plan.update(extra)
    return plan


def build(plan):
    with mock.patch.object(announce, "probe", fake_probe):
        timeline, total = announce.voice_timeline(plan)
        return timeline, total, announce.place(plan, timeline)


class Anchors(unittest.TestCase):
    def setUp(self):
        with mock.patch.object(announce, "probe", fake_probe):
            self.tl, self.total = announce.voice_timeline(make_plan())

    def test_timeline_offsets(self):
        self.assertEqual([t["offset"] for t in self.tl], [0.0, 4.0])
        self.assertEqual([t["dur"] for t in self.tl], [4.0, 5.5])
        self.assertAlmostEqual(self.total, 9.5)
        t = self.tl[1]  # keys captions.caption_words and the later render need
        self.assertEqual((t["i"], t["id"], t["src"], t["start"], t["end"]), (1, "pickup", REC_B, 20.0, 25.5))
        self.assertEqual(t["seg"]["id"], "pickup")
        self.assertEqual((t["seg"]["start"], t["seg"]["end"]), (20.0, 25.5))
        self.assertIn("info", t)
        self.assertIn("path", t)

    def test_end_clamped_to_recording(self):
        plan = make_plan(voice=[{"id": "x", "src": REC_B, "start": 28.0, "end": 99.0}])
        with mock.patch.object(announce, "probe", fake_probe):
            tl, total = announce.voice_timeline(plan)
        self.assertAlmostEqual(total, 2.0)
        self.assertEqual(tl[0]["seg"]["end"], 30.0)

    def test_to_out_maps_source_time(self):
        self.assertAlmostEqual(announce.to_out(self.tl, "intro", 11.0), 1.0)
        self.assertAlmostEqual(announce.to_out(self.tl, "pickup", 22.5), 4.0 + 2.5)
        self.assertAlmostEqual(announce.to_out(self.tl, "pickup", 20.0), 4.0)

    def test_at_defaults_to_segment_start(self):
        self.assertAlmostEqual(announce.to_out(self.tl, "pickup"), 4.0)
        self.assertAlmostEqual(announce.to_out(self.tl, "intro", None), 0.0)

    def test_at_outside_segment(self):
        with self.assertRaises(SystemExit) as cm:
            announce.to_out(self.tl, "pickup", 30, what="cutaway 2")
        self.assertEqual(str(cm.exception), "cutaway 2: at 30 is outside voice segment pickup (20-25.5)")
        with self.assertRaises(SystemExit):
            announce.to_out(self.tl, "pickup", 25.5)  # the end itself is already outside
        with self.assertRaises(SystemExit):
            announce.to_out(self.tl, "intro", 9.9)

    def test_id_or_number(self):
        self.assertAlmostEqual(announce.to_out(self.tl, 2, 21.0), 5.0)
        self.assertAlmostEqual(announce.to_out(self.tl, "2", 21.0), 5.0)
        self.assertAlmostEqual(announce.to_out(self.tl, 1, 10.5), 0.5)
        self.assertAlmostEqual(announce.to_out(self.tl, "intro", 10.5), 0.5)

    def test_unknown_segment(self):
        for on in ("nope", 3, 0, None):
            with self.assertRaises(SystemExit):
                announce.to_out(self.tl, on, 10.5)


class Placement(unittest.TestCase):
    def test_cutaway_and_logo_get_output_time(self):
        plan = make_plan(
            cutaways=[{"on": "pickup", "at": 22.0, "dur": 2.0, "src": "inbox/trailer.mp4", "from": 3.0}],
            logos=[{"on": 1, "at": 10.5, "dur": 1.6, "file": "inbox/logo.mov"}])
        _, _, placed = build(plan)
        c, lg = placed["cutaways"][0], placed["logos"][0]
        self.assertAlmostEqual(c["out"], 6.0)
        self.assertEqual(c["layout"] in ("full", "stacked", "fit"), True)
        self.assertAlmostEqual(lg["out"], 0.5)
        self.assertAlmostEqual(lg["dur"], 1.6)
        self.assertTrue(lg["info"]["alpha"])

    def test_cutaway_layout_defaults_to_full(self):
        plan = make_plan(cutaways=[
            {"on": "intro", "at": 11.0, "src": "inbox/trailer.mp4"},                       # vertical source
            {"on": "intro", "at": 12.0, "src": "inbox/flat.mp4"},                          # horizontal source
            {"on": "pickup", "at": 21.0, "src": "inbox/trailer.mp4", "layout": "fit"}])
        got = [c["layout"] for c in build(plan)[2]["cutaways"]]
        self.assertEqual(got, ["full", "full", "fit"])

    def test_auto_sfx(self):
        plan = make_plan(logos=[{"on": "intro", "at": 11.0, "file": "inbox/logo.mov"}])
        words = [{"start": 5.0, "end": 6.0, "word": "BOUNTY SMP", "seg": 1, "big": True},
                 {"start": 6.0, "end": 6.4, "word": "ja", "seg": 1}]
        with mock.patch.object(announce, "probe", fake_probe):
            tl, _ = announce.voice_timeline(plan)
            sfx = announce.place(plan, tl, words)["sfx"]
        hit = next(e for e in sfx if e["file"] == "sfx/Hit_5.wav")
        pop = next(e for e in sfx if e["file"] == "sfx/pop.mp3")
        self.assertAlmostEqual(hit["out"], 1.0 + 0.12)
        self.assertEqual(hit["gain_db"], -6)
        self.assertAlmostEqual(pop["out"], 5.0)
        self.assertEqual(pop["gain_db"], -12)
        self.assertEqual(len(sfx), 2)

    def test_logo_own_sfx(self):
        plan = make_plan(logos=[{"on": "intro", "at": 11.0, "file": "inbox/logo.mov", "sfx": "sfx/pop.mp3",
                                 "sfx_db": -8},
                                {"on": "intro", "at": 12.0, "file": "inbox/logo.mov", "sfx": None}])
        with mock.patch.object(announce, "probe", fake_probe):
            tl, _ = announce.voice_timeline(plan)
            sfx = announce.place(plan, tl, [])["sfx"]
        self.assertEqual(len(sfx), 1)
        self.assertEqual(sfx[0]["file"], "sfx/pop.mp3")
        self.assertEqual(sfx[0]["gain_db"], -8)
        self.assertAlmostEqual(sfx[0]["out"], 1.0 + 0.12)

    def test_auto_sfx_off(self):
        plan = make_plan(auto_sfx=False, logos=[{"on": "intro", "file": "inbox/logo.mov"}])
        words = [{"start": 5.0, "end": 6.0, "word": "BOUNTY SMP", "seg": 1, "big": True}]
        with mock.patch.object(announce, "probe", fake_probe):
            tl, _ = announce.voice_timeline(plan)
            self.assertEqual(announce.place(plan, tl, words)["sfx"], [])

    def test_plan_sfx_on_segment_time(self):
        plan = make_plan(sfx=[{"on": "pickup", "at": 21.0, "file": "sfx/pop.mp3", "gain_db": -3}])
        sfx = build(plan)[2]["sfx"]
        self.assertAlmostEqual(sfx[0]["out"], 5.0)
        self.assertEqual(sfx[0]["gain_db"], -3)

    def test_logo_without_alpha_warns(self):
        plan = make_plan(logos=[{"on": "intro", "at": 11.0, "file": "inbox/flat.mp4"},
                                {"on": "intro", "at": 12.0, "file": "inbox/logo.mov"}])
        tl, total, placed = build(plan)
        warns = announce.warnings_for(plan, tl, placed, total)
        self.assertEqual(len([w for w in warns if "alpha" in w]), 1)
        self.assertTrue(any("flat.mp4" in w and "alpha" in w for w in warns))

    def test_command_without_done_warns(self):
        plan = make_plan(commands=[{"at": 1.0, "src": REC_B, "said": "add this after the sentence", "done": ""},
                                   {"at": 2.0, "src": REC_B, "said": "knip dit"},
                                   {"at": 3.0, "src": REC_B, "said": "cut", "done": "dropped take 1"}])
        tl, total, placed = build(plan)
        warns = [w for w in announce.warnings_for(plan, tl, placed, total) if "done" in w]
        self.assertEqual(len(warns), 2)
        self.assertIn("add this after the sentence", warns[0])

    def test_over_35_seconds_warns(self):
        plan = make_plan(voice=[{"id": "a", "src": REC_A, "start": 0, "end": 40}])
        tl, total, placed = build(plan)
        self.assertTrue(any("35" in w for w in announce.warnings_for(plan, tl, placed, total)))
        tl, total, placed = build(make_plan())
        self.assertEqual(announce.warnings_for(make_plan(), tl, placed, total), [])

    def test_end_card_and_total(self):
        plan = make_plan()
        with mock.patch.object(announce, "probe", fake_probe):
            tl, voice = announce.voice_timeline(plan)
            card = announce.end_card(plan, voice)
            placed = announce.place(plan, tl, card=card)
        self.assertEqual((card["dur"], card["sound"]), (1.5, "sfx/whoosh.mp3"))
        self.assertAlmostEqual(card["start"], 9.5)
        self.assertTrue(any(e["file"] == "sfx/whoosh.mp3" and e["out"] > 9.5 for e in placed["sfx"]))
        self.assertIsNone(announce.end_card(make_plan(end_card=False), 9.5))
        self.assertEqual(announce.end_card(make_plan(end_card={"dur": 2}), 9.5)["sound"], "sfx/whoosh.mp3")

    def test_cutaway_outside_segment_names_the_cutaway(self):
        plan = make_plan(cutaways=[{"on": "intro", "at": 3.0, "src": "inbox/trailer.mp4"}])
        with self.assertRaises(SystemExit) as cm:
            build(plan)
        self.assertIn("cutaway 1: at 3 is outside voice segment intro (10-14)", str(cm.exception))


class CutPlan(unittest.TestCase):
    def test_tail_and_print(self):
        """Tail segments follow the voice and the end card follows them; the cut plan prints it all."""
        import io
        import render
        plan = make_plan(
            big=["BOUNTY SMP"], commands=[{"at": 22.0, "src": REC_B, "said": "knip dit", "done": "cut"}],
            cutaways=[{"on": "intro", "at": 11.0, "src": "inbox/trailer.mp4"}],
            logos=[{"on": "pickup", "at": 21.0, "file": "inbox/logo.mov"}],
            tail=[{"src": "sfx/pop.mp3", "start": 2.0, "end": 5.0, "sfx": [{"at": 3.0, "file": "sfx/pop.mp3"}]}])
        with mock.patch.object(announce, "probe", fake_probe), mock.patch.object(render, "probe", fake_probe):
            tl, voice = announce.voice_timeline(plan)
            tail, tail_total = announce.tail_timeline(plan, len(tl), voice)
            card = announce.end_card(plan, voice + tail_total)
            total = voice + tail_total + card["dur"]
            words = [{"start": 0.1, "end": 1.0, "word": "BOUNTY SMP", "seg": 0, "big": True},
                     {"start": 1.0, "end": 1.4, "word": "ja", "seg": 0}]
            placed = announce.place(plan, tl, words, tail, card)
            out = io.StringIO()
            with mock.patch("sys.stdout", out):
                announce.print_plan(plan, tl, tail, placed, announce.chunk(words), voice, total, card,
                                    announce.warnings_for(plan, tl, placed, total))
        self.assertEqual((tail[0]["i"], tail[0]["offset"]), (2, 9.5))
        self.assertAlmostEqual(total, 9.5 + 3.0 + 1.5)
        tail_hit = next(e for e in placed["sfx"] if e["out"] == 9.5 + 1.0)  # tail sfx at 3.0 in a 2.0-5.0 cut
        self.assertEqual(tail_hit["gain_db"], announce.SFX_DB)
        text = out.getvalue()
        for want in ("[BIG] BOUNTY SMP", "knip dit", "T1", "END", "Total: 14.0s", "pop.mp3"):
            self.assertIn(want, text)


def chain_labels(graph):
    """(inputs, outputs) per filter chain: the [label]s at its start and at its end."""
    out = []
    for c in (c.strip() for c in graph.replace(";\n", ";").split(";")):
        ins = re.match(r"^((?:\[[^\]]+\])*)", c).group(1)
        outs = re.search(r"((?:\[[^\]]+\])*)$", c).group(1)
        out.append((re.findall(r"\[([^\]]+)\]", ins), re.findall(r"\[([^\]]+)\]", outs)))
    return out


def graph_of(plan, words=(), tail_probe=False):
    """announce.build_graph on a fake-probed plan -> (inputs as strings, graph, total)."""
    import render
    with mock.patch.object(announce, "probe", fake_probe), mock.patch.object(render, "probe", fake_probe):
        tl, voice = announce.voice_timeline(plan)
        tail, tail_total = announce.tail_timeline(plan, len(tl), voice)
        card = announce.end_card(plan, voice + tail_total)
        total = voice + tail_total + (card["dur"] if card else 0)
        placed = announce.place(plan, tl, words, tail, card)
        inputs, graph = announce.build_graph(plan, tl, tail, total, placed, Path("captions.ass"))
    return [str(x) for x in inputs], graph, total


def input_index(inputs, name):
    """-i positions (input numbers) of every input whose path ends in name."""
    files = [inputs[k + 1] for k, a in enumerate(inputs) if a == "-i"]
    return [n for n, f in enumerate(files) if f.replace("\\", "/").endswith(name)]


class Graph(unittest.TestCase):
    def full_plan(self, **extra):
        return make_plan(
            voice=[{"id": "intro", "src": REC_B, "start": 10.0, "end": 14.0},
                   {"id": "dates", "src": REC_B, "start": 15.0, "end": 18.0},
                   {"id": "pickup", "src": REC_A, "start": 20.0, "end": 25.5}],
            camera={"focus_x": 0.47}, big=["BOUNTY SMP"],
            cutaways=[{"on": "intro", "at": 11.0, "dur": 2.0, "src": "inbox/trailer.mp4", "from": 3.0}],
            logos=[{"on": "intro", "at": 10.2, "dur": 1.6, "file": "inbox/logo.mov"},
                   {"on": "dates", "at": 16.0, "dur": 1.2, "file": "inbox/logo.png", "bg": "none"}],
            **extra)

    def test_labels_wire_up(self):
        """Every label is produced by one chain and consumed by one (ffmpeg rejects anything else)."""
        _, graph, _ = graph_of(self.full_plan())
        made, used = [], []
        for ins, outs in chain_labels(graph):
            made += outs
            used += [x for x in ins if not re.fullmatch(r"\d+:[av](:\d+)?", x)]
        self.assertEqual(len(made), len(set(made)), "a label is produced twice")
        self.assertEqual(sorted(made), sorted(used + ["vout", "aout"]))

    def test_voice_inputs_first(self):
        inputs, _, _ = graph_of(self.full_plan())
        self.assertEqual(inputs[:5], ["-ss", "10.000", "-t", "4.000", "-i"])
        self.assertEqual(inputs[6:11], ["-ss", "15.000", "-t", "3.000", "-i"])
        self.assertEqual(input_index(inputs, "rec-b.mp4"), [0, 1])
        self.assertEqual(input_index(inputs, "rec-a.mp4"), [2])
        self.assertEqual(input_index(inputs, "trailer.mp4"), [3])  # muted: video only, no SFX input

    def test_punch_on_every_other_segment(self):
        _, graph, _ = graph_of(self.full_plan())
        head = r"\[(\d+):v\]setpts=PTS-STARTPTS,fps=30,[^;]*\[v\d\]"  # talking_head chains
        heads = {int(m.group(1)): m.group(0) for m in re.finditer(head, graph)}
        self.assertEqual([("1.08" in heads[i]) for i in (0, 1, 2)], [False, True, False])
        self.assertIn("(iw-ow)*0.47", heads[0])  # horizontal recording: plan camera focus_x
        self.assertIn("concat=n=3:v=1:a=1[vc][ac]", graph)

    def test_cutaway_overlay(self):
        inputs, graph, _ = graph_of(self.full_plan())
        f = [k for k, a in enumerate(inputs) if a == "-i"][input_index(inputs, "trailer.mp4")[0]]
        self.assertEqual(inputs[f - 4:f], ["-ss", "3.000", "-t", "2.000"])
        self.assertIn("setpts=PTS-STARTPTS+1.000/TB[cw1p]", graph)
        self.assertIn("overlay=eof_action=pass:enable='between(t,1.000,3.000)'[cw1]", graph)

    def test_logo_start_matches_its_pts(self):
        inputs, graph, _ = graph_of(self.full_plan())
        png = input_index(inputs, "logo.png")[0]
        mov = input_index(inputs, "logo.mov")[0]
        files = [k for k, a in enumerate(inputs) if a == "-i"]
        self.assertEqual(inputs[files[png] - 4:files[png]], ["-loop", "1", "-t", "1.200"])
        self.assertEqual(inputs[files[mov] - 2:files[mov]], ["-t", "1.600"])
        self.assertNotIn("-loop", inputs[files[mov] - 4:files[mov]])
        for n, idx, start, dur in ((1, mov, 0.2, 1.6), (2, png, 5.0, 1.2)):
            prep = re.search(rf"\[{idx}:v\]format=rgba,scale=(\d+):-1,setpts=PTS-STARTPTS\+([\d.]+)/TB\[lg{n}\]",
                             graph)
            self.assertIsNotNone(prep, f"logo {n} input chain")
            self.assertAlmostEqual(float(prep.group(2)), start)
            window = re.search(rf"\[lg{n}\]fps=30,trim=end=([\d.]+),", graph)
            self.assertAlmostEqual(float(window.group(1)), start + dur)
            slam = re.search(rf"enable='between\(t,([\d.]+),[\d.]+\)',setsar=1,format=yuv420p\[vl{n}\]", graph)
            self.assertAlmostEqual(float(slam.group(1)), start)
        self.assertIn("[vl1bg]", graph)          # logo 1: blurred background (default)
        self.assertNotIn("[vl2bg]", graph)       # logo 2: bg none

    def test_logo_without_alpha_is_a_cutaway(self):
        plan = make_plan(logos=[{"on": "intro", "at": 11.0, "dur": 1.5, "file": "inbox/flat.mp4"}])
        _, graph, _ = graph_of(plan)
        self.assertNotIn("[vl1]", graph)
        self.assertIn("overlay=eof_action=pass:enable='between(t,1.000,2.500)'[lc1]", graph)

    def test_cutaway_audio_goes_to_sfx(self):
        plan = make_plan(cutaways=[{"on": "pickup", "at": 21.0, "dur": 2.0, "src": "inbox/trailer.mp4",
                                    "from": 3.0, "gain_db": -18}])
        inputs, graph, _ = graph_of(plan)
        self.assertEqual(len(input_index(inputs, "trailer.mp4")), 2)  # picture + its sound on the SFX bus
        self.assertIn("atrim=start=3.000,asetpts=PTS-STARTPTS,atrim=end=2.000", graph)
        self.assertIn("volume=-18dB,adelay=delays=5000:all=1", graph)

    def test_end_card(self):
        inputs, graph, total = graph_of(make_plan())
        self.assertAlmostEqual(total, 11.0)
        self.assertIn("tpad=stop_mode=clone:stop_duration=1.500,gblur=sigma=30:enable='gte(t,9.500)'[vend]", graph)
        self.assertNotIn("hue=s=", graph)  # blurred only, not greyed (2026-11-17)
        self.assertIn("[ac]apad=whole_dur=11.000[acp]", graph)
        self.assertIn("[acp]highpass", graph)
        self.assertIn("whoosh.mp3", " ".join(inputs))
        _, graph, total = graph_of(make_plan(end_card=False))
        self.assertAlmostEqual(total, 9.5)
        self.assertNotIn("tpad", graph)

    def test_tail_follows_voice(self):
        plan = make_plan(tail=[{"src": "sfx/pop.mp3", "start": 2.0, "end": 5.0, "layout": "full"}])
        inputs, graph, total = graph_of(plan)
        self.assertAlmostEqual(total, 9.5 + 3.0 + 1.5)
        self.assertEqual(inputs[12:16], ["-ss", "2.000", "-t", "3.000"])
        self.assertIn("[2:v]setpts=PTS-STARTPTS,fps=30[s2h0]", graph)  # render.py's segment_video
        self.assertIn("concat=n=3:v=1:a=1[vc][ac]", graph)
        self.assertIn("gte(t,12.500)", graph)

    def test_media_input(self):
        self.assertEqual(announce.media_input("a.png", 1.5), ["-loop", "1", "-t", "1.500", "-i", "a.png"])
        self.assertEqual(announce.media_input("a.mov", 1.5), ["-t", "1.500", "-i", "a.mov"])
        self.assertEqual(announce.media_input("a.mp4", 2, 4.25), ["-ss", "4.250", "-t", "2.000", "-i", "a.mp4"])
        self.assertEqual(announce.media_input("a.jpg", 2, 4.25), ["-loop", "1", "-t", "2.000", "-i", "a.jpg"])


class CaptionHeight(unittest.TestCase):
    def ass_pos(self, plan):
        from captions import write_ass
        ass = temp_dir("tests", "announce") / "captions.ass"
        words = [{"start": 0.1, "end": 0.5, "word": "hallo", "seg": 0}]
        write_ass(ass, words, 3.0, None, announce.caption_opts(plan))
        return re.search(r",Caption,,0,0,0,,\{\\pos\((\d+),(\d+)\)", ass.read_text(encoding="utf-8")).group(2)

    def test_default_is_over_the_chest(self):
        self.assertEqual(self.ass_pos(make_plan()), "1300")

    def test_plan_caption_y_wins(self):
        self.assertEqual(self.ass_pos(make_plan(caption_y=1200)), "1200")

    def test_dry_run_and_warning_use_it(self):
        import io
        plan = make_plan()
        tl, total, placed = build(plan)
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            announce.print_plan(plan, tl, [], placed, [], total, total, None, [])
        self.assertIn("Captions at y 1300", out.getvalue())
        self.assertEqual(announce.warnings_for(plan, tl, placed, total), [])  # 1300 is above the bottom 20%
        plan = make_plan(caption_y=1600)
        self.assertTrue(any("bottom 20%" in w for w in announce.warnings_for(plan, tl, placed, total)))


class Log(unittest.TestCase):
    def test_log_note(self):
        plan = make_plan(big=["BOUNTY SMP"], commands=[{"at": 22.0, "src": REC_B, "said": "knip dit", "done": "cut"}],
                         cutaways=[{"on": "intro", "at": 11.0, "src": "inbox/trailer.mp4"}],
                         logos=[{"on": "pickup", "at": 21.0, "file": "inbox/logo.mov"}])
        words = [{"start": 0.1, "end": 1.0, "word": "BOUNTY SMP", "seg": 0, "big": True}]
        with mock.patch.object(announce, "probe", fake_probe):
            tl, voice = announce.voice_timeline(plan)
            card = announce.end_card(plan, voice)
            placed = announce.place(plan, tl, words, (), card)
        notes = temp_dir("tests", "announce", "notes")
        for f in notes.glob("*.md"):
            f.unlink()
        check = {"duration": 11.0, "width": 1080, "height": 1920, "fps": 30.0, "lufs": -14.0, "peak": -1.6}
        out = common.OUTPUT / "t.mp4"
        with mock.patch.object(announce, "CLIP_NOTES", notes):
            note = announce.write_log(plan, tl, [], 11.0, out, check, placed, card)
            text = note.read_text(encoding="utf-8")
            announce.write_log(plan, tl, [], 11.0, out, check, placed, card)  # a second render appends
        self.assertEqual(note.parent, notes)
        for want in ("type: announcement", "tags: [clip, announcement]", "duration: 11.0", "| 2 | 00:04.00-00:09.50",
                     "trailer.mp4", "logo.mov", "knip dit", "Hit_5.wav", "BOUNTY SMP", "## Feedback\n- (to fill in)",
                     '"type": "announcement"',
                     'sources: ["inbox/logo.mov", "inbox/rec-a.mp4", "inbox/rec-b.mp4", "inbox/trailer.mp4"]'):
            self.assertIn(want, text)
        self.assertEqual(note.read_text(encoding="utf-8").count("## Render"), 2)


class Preview(unittest.TestCase):
    """--preview: the next temp/previews/<name>-v<n>.mp4 and its stub note, nothing in output/ or notes/clips/."""
    def setUp(self):
        self.previews = temp_dir("tests", "announce", "previews")
        self.notes = temp_dir("tests", "announce", "preview-notes")
        for d in (self.previews, self.notes):
            for f in d.iterdir():
                f.unlink()
        patches = [mock.patch.object(announce, "temp_dir", lambda *parts: self.previews),
                   mock.patch.object(announce, "CLIP_NOTES", self.notes),
                   mock.patch.object(announce, "next_output", side_effect=AssertionError("output/ used"))]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_deliver_preview_takes_next_version(self):
        (self.previews / "promo-v1.mp4").write_bytes(b"old")
        fine = lambda master, out: (out.write_bytes(b"new"), {"duration": 2.0})[1]  # noqa: E731
        out, stub, check = announce.deliver(Path("m.mkv"), "promo", preview=True, export=fine)
        self.assertEqual((out.name, stub.name, check), ("promo-v2.mp4", "promo-v2.md", {"duration": 2.0}))
        self.assertEqual(out.read_bytes(), b"new")
        self.assertFalse((self.previews / "promo-v2.part.mp4").exists())

    def test_deliver_without_preview_goes_to_output(self):
        target = self.previews / "promo.mp4"
        with mock.patch.object(announce, "next_output", return_value=target) as nxt:
            out, stub, check = announce.deliver(Path("m.mkv"), "promo", overwrite=True,
                                                export=lambda master, out: {"duration": 1.0})
        nxt.assert_called_once_with("promo", True)
        self.assertEqual((out, stub, check), (target, None, {"duration": 1.0}))

    def test_log_note_to_stub(self):
        plan = make_plan()
        with mock.patch.object(announce, "probe", fake_probe):
            tl, voice = announce.voice_timeline(plan)
            card = announce.end_card(plan, voice)
            placed = announce.place(plan, tl, [], (), card)
        check = {"duration": 11.0, "width": 1080, "height": 1920, "fps": 30.0, "lufs": -14.0, "peak": -1.6}
        stub = self.previews / "promo-v2.md"
        note = announce.write_log(plan, tl, [], 11.0, self.previews / "promo-v2.mp4", check, placed, card, note=stub)
        self.assertEqual(note, stub)
        self.assertIn("type: announcement", stub.read_text(encoding="utf-8"))
        self.assertEqual(list(self.notes.iterdir()), [])

    def test_preview_with_overwrite_refused(self):
        err = io.StringIO()
        argv = ["announce.py", "p.json", "--preview", "--overwrite"]
        with mock.patch.object(sys, "argv", argv), mock.patch("sys.stderr", err):
            with self.assertRaises(SystemExit):
                announce.main()
        self.assertIn("--preview cannot be combined with --overwrite", err.getvalue())


    def test_source_compiles_without_warnings(self):
        """A job runs announce.py as __main__ with stderr in its output: a SyntaxWarning would show on screen."""
        import warnings
        src = (HERE.parent / "scripts" / "announce.py").read_text(encoding="utf-8")
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            compile(src, "announce.py", "exec")


class Loading(unittest.TestCase):
    def write(self, plan):
        p = temp_dir("tests", "announce") / "plan.json"
        p.write_text(json.dumps(plan), encoding="utf-8")
        return p

    def good(self, **extra):
        seg = {"src": "sfx/pop.mp3", "start": 0, "end": 1}  # any existing file will do: load never probes
        return {"type": "announcement", "voice": [{"id": "a", **seg}, {"id": "b", **seg}], **extra}

    def test_load_ok(self):
        self.assertEqual(announce.load(self.write(self.good()))["voice"][1]["id"], "b")

    def test_duplicate_ids_rejected(self):
        plan = self.good()
        plan["voice"][1]["id"] = "a"
        with self.assertRaises(SystemExit) as cm:
            announce.load(self.write(plan))
        self.assertIn("duplicate", str(cm.exception))

    def test_wrong_type_or_empty_voice(self):
        for plan in ({**self.good(), "type": "clip"}, {**self.good(), "voice": []}):
            with self.assertRaises(SystemExit):
                announce.load(self.write(plan))

    def test_missing_file_rejected(self):
        plan = self.good(cutaways=[{"on": "a", "src": "inbox/does-not-exist.mp4"}])
        with self.assertRaises(SystemExit) as cm:
            announce.load(self.write(plan))
        self.assertIn("does-not-exist.mp4", str(cm.exception))


class Probe(unittest.TestCase):
    def test_alpha_formats(self):
        for fmt in ("rgba", "argb", "bgra", "abgr", "yuva420p", "yuva444p10le", "ya8", "gbrap", "rgba64le"):
            self.assertTrue(common.has_alpha(fmt), fmt)
        for fmt in ("yuv420p", "rgb24", "gray", "gbrp", "yuv444p10le", "", None):
            self.assertFalse(common.has_alpha(fmt), fmt)

    def test_image_probe_does_not_crash(self):
        png = common.ROOT / "inbox" / "BOUNTULOGO_01.png"
        if not png.exists():
            self.skipTest("no png in inbox/")
        info = common.probe(png)
        self.assertIsNone(info["duration"])
        self.assertIn("alpha", info)


if __name__ == "__main__":
    unittest.main()
