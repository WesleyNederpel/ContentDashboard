"""transcribe.transcribe_long: chunked, resumable transcription of long audio (no model, no network).

    python -m unittest tests.test_transcribe_long -v
"""
import contextlib
import io
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import transcribe  # noqa: E402
from common import FFMPEG, temp_dir  # noqa: E402

CHUNK = 10


def seg(start, text="x"):
    return {"start": start, "end": start + 1, "text": text,
            "words": [{"start": start, "end": start + 1, "word": text, "p": 0.9}]}


class FakeDecode:
    """decode(samples, offset): one absolute-time segment per chunk; records every call."""

    def __init__(self, fail_on=None, message="CUDA out of memory"):
        self.calls, self.fail_on, self.message = [], fail_on, message

    def __call__(self, samples, offset):
        self.calls.append((offset, len(samples)))
        if offset == self.fail_on:
            raise RuntimeError(self.message)
        return [seg(offset + 1)]


class TranscribeLong(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = temp_dir("test-transcribe-long")
        cls.audio = cls.tmp / "tone.wav"
        subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=25",
                        "-ac", "1", "-ar", "16000", str(cls.audio)], check=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.out = self.tmp / "out"
        shutil.rmtree(self.out, ignore_errors=True)

    def run_long(self, decode, **kw):
        return transcribe.transcribe_long(self.audio, self.out, chunk=CHUNK, decode=decode, **kw)

    def test_chunks_and_absolute_times(self):
        data = self.run_long(FakeDecode())
        self.assertEqual([s["start"] for s in data["segments"]], [1, 11, 21])
        self.assertEqual([p.name for p in sorted((self.out / "chunks").glob("*.json"))],
                         ["0000.json", "0001.json", "0002.json"])
        self.assertAlmostEqual(data["duration"], 25, delta=0.5)
        self.assertEqual(data["language"], "nl")
        self.assertEqual(data["model"], "large-v3-turbo")
        saved = json.loads((self.out / "transcript.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, data)

    def test_resume_skips_written_chunks(self):
        (self.out / "chunks").mkdir(parents=True)
        (self.out / "chunks" / "0000.json").write_text(
            json.dumps({"device": "cuda", "segments": [seg(2, "old")]}), encoding="utf-8")
        decode = FakeDecode()
        data = self.run_long(decode)
        self.assertEqual([offset for offset, _ in decode.calls], [10, 20])
        self.assertEqual([s["text"] for s in data["segments"]], ["old", "x", "x"])

    def test_never_loads_whole_file(self):
        decode = FakeDecode()
        self.run_long(decode)
        self.assertEqual(len(decode.calls), 3)
        for _, n in decode.calls:
            self.assertLessEqual(n, CHUNK * 16000)
        self.assertGreater(decode.calls[0][1], CHUNK * 16000 * 0.9)  # a real 10 s chunk
        self.assertAlmostEqual(decode.calls[2][1], 5 * 16000, delta=1600)  # the 5 s remainder

    def test_device_recorded(self):
        info = mock.Mock(duration=0)
        with mock.patch.object(transcribe, "_get_model", return_value=("model", "cuda")) as get_model, \
                mock.patch.object(transcribe, "_decode", side_effect=lambda *a, **k: ([seg(1)], info)) as dec:
            data = self.run_long(None)
        get_model.assert_called_once_with("large-v3-turbo")
        self.assertEqual(data["device"], "cuda")
        self.assertEqual(dec.call_args.args[0], "model")
        self.assertEqual(dec.call_args.args[2], "nl")
        # the default decode shifts chunk-relative times to absolute
        self.assertEqual([s["start"] for s in data["segments"]], [1, 11, 21])
        self.assertEqual([w["start"] for s in data["segments"] for w in s["words"]], [1, 11, 21])

    def test_oom_falls_back_to_cpu(self):
        cpu = FakeDecode()
        with mock.patch.object(transcribe, "_cpu_decode", return_value=cpu) as make_cpu,                 contextlib.redirect_stdout(io.StringIO()):
            data = self.run_long(FakeDecode(fail_on=10))
        make_cpu.assert_called_once_with("large-v3-turbo", "nl")
        self.assertEqual([offset for offset, _ in cpu.calls], [10, 20])  # chunk 1 retried, chunk 2 follows
        self.assertEqual(sorted(p.name for p in (self.out / "chunks").glob("*.json")),
                         ["0000.json", "0001.json", "0002.json"])
        self.assertEqual([s["start"] for s in data["segments"]], [1, 11, 21])
        self.assertEqual(data["device"], "cpu")

    def test_other_errors_are_not_swallowed(self):
        with mock.patch.object(transcribe, "_cpu_decode") as make_cpu:
            with self.assertRaises(RuntimeError):
                self.run_long(FakeDecode(fail_on=10, message="something else"))
        make_cpu.assert_not_called()


class CudaDlls(unittest.TestCase):
    """pip's nvidia-cublas-cu12 puts its DLLs in site-packages/nvidia/*/bin; ctranslate2 only looks in its own folder."""

    def test_nvidia_bin_dirs_are_added(self):
        root = temp_dir("test_cuda_dlls") / "nvidia"
        shutil.rmtree(root.parent, ignore_errors=True)
        (root / "cublas" / "bin").mkdir(parents=True)
        (root / "cuda_runtime" / "include").mkdir(parents=True)  # no bin: skipped
        self.addCleanup(shutil.rmtree, root.parent, ignore_errors=True)
        spec = mock.Mock(submodule_search_locations=[str(root)])
        with mock.patch.object(transcribe.sys, "platform", "win32"), \
                mock.patch("importlib.util.find_spec", return_value=spec), \
                mock.patch.object(transcribe.os, "add_dll_directory", create=True) as add, \
                mock.patch.dict(transcribe.os.environ, {"PATH": "C:\\old"}):
            transcribe._add_cuda_dlls()
            path = transcribe.os.environ["PATH"]
        add.assert_called_once_with(str(root / "cublas" / "bin"))
        self.assertEqual(path, str(root / "cublas" / "bin") + transcribe.os.pathsep + "C:\\old")

    def test_directory_already_on_path_is_skipped(self):
        root = temp_dir("test_cuda_dlls2") / "nvidia"
        shutil.rmtree(root.parent, ignore_errors=True)
        (root / "cublas" / "bin").mkdir(parents=True)
        self.addCleanup(shutil.rmtree, root.parent, ignore_errors=True)
        spec = mock.Mock(submodule_search_locations=[str(root)])
        on_path = str(root / "cublas" / "bin") + transcribe.os.pathsep + r"C:\old"
        with mock.patch.object(transcribe.sys, "platform", "win32"),                 mock.patch("importlib.util.find_spec", return_value=spec),                 mock.patch.object(transcribe.os, "add_dll_directory", create=True) as add,                 mock.patch.dict(transcribe.os.environ, {"PATH": on_path}):
            transcribe._add_cuda_dlls()
            self.assertEqual(transcribe.os.environ["PATH"], on_path)
        add.assert_not_called()

    def test_oserror_in_dll_setup_falls_back_to_the_cpu(self):
        calls = []

        class FakeModel:
            def __init__(self, name, device, compute_type):
                calls.append(device)
                if device == "cuda":
                    raise AssertionError("cuda must not be reached")

        fake = mock.Mock(WhisperModel=FakeModel)
        with mock.patch.dict(sys.modules, {"faster_whisper": fake}),                 mock.patch.dict(transcribe._models, clear=True),                 mock.patch.object(transcribe, "_add_cuda_dlls", side_effect=OSError("broken nvidia folder")):
            model, device = transcribe._get_model("tiny")
        self.assertEqual(device, "cpu")
        self.assertEqual(calls, ["cpu"])

    def test_no_nvidia_packages_is_fine(self):
        with mock.patch.object(transcribe.sys, "platform", "win32"), \
                mock.patch("importlib.util.find_spec", return_value=None), \
                mock.patch.object(transcribe.os, "add_dll_directory", create=True) as add:
            transcribe._add_cuda_dlls()
        add.assert_not_called()


if __name__ == "__main__":
    unittest.main()
