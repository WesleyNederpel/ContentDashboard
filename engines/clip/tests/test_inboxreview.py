"""inboxreview: the store of inbox and announcement previews, one file per plan stem in data/inbox-review/."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import inboxreview  # noqa: E402


class InboxReview(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "data" / "inbox-review"

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_folder_is_empty(self):
        self.assertEqual(inboxreview.load(self.dir), {})
        self.assertIsNone(inboxreview.get("funny", self.dir))

    def test_put_get_and_load_round_trip(self):
        entries = {"funny": {"plan": "funny.json", "files": ["inbox/a.mp4"], "state": "rendering"},
                   "promo": {"plan": "promo.json", "files": [], "folder": "inbox/promo", "state": "preview"}}
        for name, e in entries.items():
            inboxreview.put(name, e, self.dir)
        self.assertEqual(inboxreview.load(self.dir), entries)
        self.assertEqual(inboxreview.get("promo", self.dir), entries["promo"])
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["funny.json", "promo.json"])   # no .tmp left

    def test_put_leaves_other_entries_alone(self):
        """Both PCs' dashboards write the synced store: saving one entry must never rewrite another's file."""
        inboxreview.put("funny", {"state": "preview"}, self.dir)
        inboxreview.put("promo", {"state": "preview"}, self.dir)
        inboxreview.load(self.dir)                                         # this PC read both ...
        (self.dir / "promo.json").write_text('{"state": "rejected"}', encoding="utf-8")   # ... the other PC rejects
        inboxreview.put("funny", {"state": "feedback"}, self.dir)
        self.assertEqual(inboxreview.load(self.dir), {"funny": {"state": "feedback"}, "promo": {"state": "rejected"}})

    def test_broken_or_odd_files_skipped(self):
        self.dir.mkdir(parents=True)
        inboxreview.put("ok", {"state": "preview"}, self.dir)
        for name, text in (("half.json", "{half"), ("list.json", "[1, 2]"), ("empty.json", ""),
                           ("ok.json.tmp", '{"state": "x"}'), ("notes.txt", "{}")):
            (self.dir / name).write_text(text, encoding="utf-8")
        (self.dir / "sub.json").mkdir()
        self.assertEqual(inboxreview.load(self.dir), {"ok": {"state": "preview"}})
        self.assertIsNone(inboxreview.get("half", self.dir))

    def test_names_that_are_not_one_file_refused(self):
        for name in ("", ".", "..", "../x", "a/b", "a\\b", ".hidden"):
            with self.assertRaises(ValueError, msg=name):
                inboxreview.put(name, {"state": "preview"}, self.dir)
            self.assertIsNone(inboxreview.get(name, self.dir), name)
        self.assertFalse(self.dir.exists() and any(self.dir.iterdir()))

    def test_written_as_utf8_json(self):
        inboxreview.put("café", {"reject_reason": "te lang – korter"}, self.dir)
        text = (self.dir / "café.json").read_text(encoding="utf-8")
        self.assertEqual(json.loads(text), {"reject_reason": "te lang – korter"})

    def test_folder_location(self):
        self.assertEqual(inboxreview.DIR.parts[-2:], ("data", "inbox-review"))


if __name__ == "__main__":
    unittest.main()
