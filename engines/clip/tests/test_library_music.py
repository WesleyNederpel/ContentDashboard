"""library.py --music: music_rows / write_music_note / music_row / licence_ok on a temp folder of ffmpeg tones."""
import codecs
import io
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import library  # noqa: E402
from common import FFMPEG, rel  # noqa: E402


def tone(path, seconds=1.0, volume=0.5):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
                    "-af", f"volume={volume}", str(path)], check=True)


class MusicLibrary(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.music = self.dir / "music"
        self.note = self.dir / "music-library.md"

    def sync(self):
        rows = library.music_rows(self.music, self.note)
        library.write_music_note(rows, self.note)
        return rows

    def test_rows_mood_length_lufs(self):
        tone(self.music / "phonk" / "a.wav", 1.5, 0.5)
        tone(self.music / "chill" / "b.wav", 1.0, 0.05)
        (self.music / "chill" / "notes.txt").write_text("not audio", encoding="utf-8")
        rows = {r["mood"]: r for r in library.music_rows(self.music, self.note)}
        self.assertEqual(set(rows), {"phonk", "chill"})
        a = rows["phonk"]
        self.assertEqual(a["file"], rel(self.music / "phonk" / "a.wav"))
        self.assertAlmostEqual(a["length"], 1.5, delta=0.1)
        self.assertIsInstance(a["lufs"], float)
        self.assertLess(rows["chill"]["lufs"], a["lufs"] - 10)
        self.assertEqual(a["licence"], "")

    def test_licence_from_sidecar(self):
        f = self.music / "epic" / "c.wav"
        tone(f)
        Path(str(f) + ".licence.txt").write_text(
            "Pixabay Content License: no attribution\nhttps://pixabay.com/x\n", encoding="utf-8")
        rows = self.sync()
        self.assertEqual(rows[0]["licence"], "Pixabay Content License: no attribution")
        self.assertTrue(library.licence_ok(f, self.note))
        self.assertIn("Pixabay Content License: no attribution", self.note.read_text(encoding="utf-8"))

    def test_licence_sidecar_encodings(self):
        """Review D3: PowerShell 5.1 `>` writes UTF-16 LE with a BOM; UTF-8 (with/without BOM) and UTF-16 BE too."""
        text = "Pixabay Content License: kein Name\nhttps://pixabay.com/x\n"
        encodings = {"utf8": text.encode("utf-8"), "bom8": codecs.BOM_UTF8 + text.encode("utf-8"),
                     "le": codecs.BOM_UTF16_LE + text.encode("utf-16-le"),
                     "be": codecs.BOM_UTF16_BE + text.encode("utf-16-be")}
        for label, raw in encodings.items():
            f = self.music / "epic" / f"{label}.wav"
            tone(f)
            Path(str(f) + ".licence.txt").write_bytes(raw)
        rows = library.music_rows(self.music, self.note)
        self.assertEqual(len(rows), 4)
        self.assertEqual({r["licence"] for r in rows}, {"Pixabay Content License: kein Name"})

    def test_bad_sidecar_and_bad_audio_are_skipped_with_a_warning(self):
        good = self.music / "epic" / "good.wav"
        tone(good)
        Path(str(good) + ".licence.txt").write_text("CC0", encoding="utf-8")
        bad_sidecar = self.music / "epic" / "bs.wav"
        tone(bad_sidecar)
        Path(str(bad_sidecar) + ".licence.txt").write_bytes(b"\xff\xfe\x41")   # odd UTF-16 body: cannot decode
        broken = self.music / "epic" / "broken.mp3"
        broken.write_bytes(b"this is not audio")
        err = io.StringIO()
        with redirect_stderr(err):
            rows = {Path(r["file"]).name: r for r in library.music_rows(self.music, self.note)}
        self.assertEqual(set(rows), {"good.wav", "bs.wav"})   # broken.mp3 skipped
        self.assertEqual(rows["good.wav"]["licence"], "CC0")
        self.assertEqual(rows["bs.wav"]["licence"], "")   # unreadable sidecar: no licence from it
        self.assertIn("broken.mp3", err.getvalue())
        self.assertIn("bs.wav.licence.txt", err.getvalue())

    def test_hand_licence_kept_on_rewrite(self):
        f = self.music / "sad" / "d.wav"
        tone(f)
        self.sync()
        text = self.note.read_text(encoding="utf-8")
        self.assertIn("type: library", text)
        self.assertIn("tags: [music]", text)
        self.assertFalse(library.licence_ok(f, self.note))
        row = f"| `{rel(f)}` | sad |"
        line = next(ln for ln in text.splitlines() if ln.startswith(row))
        cells = line.strip().strip("|").split("|")
        cells[-1] = " Mixkit Stock Music Free License "
        self.note.write_text(text.replace(line, "|" + "|".join(cells) + "|"), encoding="utf-8")
        self.assertTrue(library.licence_ok(f, self.note))
        self.sync()
        self.assertEqual(library.music_row(f, self.note)["licence"], "Mixkit Stock Music Free License")
        # the file disappears: row stays, marked removed, and no longer counts as licensed
        f.unlink()
        self.sync()
        self.assertIn("(removed)", self.note.read_text(encoding="utf-8"))
        self.assertFalse(library.licence_ok(f, self.note))
        self.sync()
        self.assertEqual(self.note.read_text(encoding="utf-8").count("(removed)"), 1)

    def test_licence_missing_is_false(self):
        f = self.music / "funny" / "e.wav"
        tone(f)
        self.sync()
        self.assertFalse(library.licence_ok(f, self.note))
        self.assertFalse(library.licence_ok(self.music / "funny" / "nope.wav", self.note))
        self.assertFalse(library.licence_ok(f, self.dir / "no-note.md"))

    def test_music_row_matches_any_spelling(self):
        f = self.music / "tense" / "f.wav"
        tone(f)
        Path(str(f) + ".licence.txt").write_text("Pixabay Content License", encoding="utf-8")
        self.sync()
        want = rel(f)
        for spelling in (want, str(f), f, str(f).replace("/", "\\"), f.parent / ".." / "tense" / "f.wav"):
            row = library.music_row(spelling, self.note)
            self.assertIsNotNone(row, spelling)
            self.assertEqual(row["file"], want)
            self.assertEqual(row["mood"], "tense")
        self.assertIsNone(library.music_row(f.parent / "other.wav", self.note))


if __name__ == "__main__":
    unittest.main()
