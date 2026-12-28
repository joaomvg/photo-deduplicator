import errno
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from photo_cache import CacheFull, open_cache
from photos import analyze, decode, run
from similarity import exclusions
from test_similarity import fixtures


class CacheTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        fixtures(self.root)

    def scan(self, cache):
        files, errors, groups = analyze([self.root], 10, lambda *_: None,
                                         lambda: False, cache=cache)
        self.assertFalse(errors)
        return files, groups

    def test_analysis_survives_process_exit(self):
        # Simulate the app going away without closing SQLite or running cleanup.
        program = """
import os, sys
from photos import analyze, open_cache
with open_cache(sys.argv[1]) as cache:
    analyze([sys.argv[1]], 10, lambda *_: os._exit(27), lambda: False,
            workers=1, cache=cache)
"""
        result = subprocess.run([sys.executable, "-c", program, str(self.root)])
        self.assertEqual(result.returncode, 27)
        with open_cache(self.root) as cache:
            self.assertEqual(len(list(cache.root.glob("*.blob"))), 1)
            with patch("photos.decode", wraps=decode) as reads:
                files, _ = self.scan(cache)
                self.assertEqual(reads.call_count, len(files)-1)

    def test_cached_review_export_and_incremental(self):
        with open_cache(self.root) as cache:
            files, groups = self.scan(cache)
            self.assertEqual(len(groups), 1)
            self.assertEqual(len(list(cache.root.glob("*.blob"))), 3)
        with open_cache(self.root) as cache:
            with patch("photos.decode", side_effect=AssertionError("original read")):
                files, groups = self.scan(cache)
                for item in groups[0]:
                    with Image.open(cache.preview(item.path)) as preview:
                        preview.load()
                        self.assertLessEqual(preview.width, 820)
                skipped = exclusions(groups, [{groups[0][0].path}])
                folder, counts = run([], self.root, scan=(files, []), skipped=skipped, cache=cache)
                self.assertEqual(counts["exported"], 1)
                self.assertEqual(counts["similar"], 2)
                self.assertEqual(list(cache.root.glob("*.blob")), [])
                self.assertTrue((folder / "large.jpg").exists())
            Image.new("RGB", (77, 120), "red").save(self.root / "new.png")
            with patch("photos.decode", wraps=decode) as reads:
                files, groups = self.scan(cache)
                skipped = exclusions(groups, [{groups[0][0].path}])
                other, counts = run([], self.root, scan=(files, []), skipped=skipped, cache=cache)
                self.assertEqual(reads.call_count, 1)
                self.assertEqual(counts["exported"], 2)
                self.assertEqual((folder/"large.jpg").read_bytes(), (other/"large.jpg").read_bytes())
                self.assertFalse(os.path.samefile(folder/"large.jpg", other/"large.jpg"))

    def test_resume_output_and_preserve_earlier_files(self):
        stopped = []
        with open_cache(self.root) as cache:
            folder, counts = run([self.root], self.root, lambda *_: stopped.append(True),
                                 lambda: bool(stopped), cache=cache)
            self.assertEqual(counts["remaining"], 2)
            first = next(folder.glob("*.jpg"))
            original = first.stat().st_mtime_ns
        with open_cache(self.root) as cache, patch("photos.decode", side_effect=AssertionError):
            resumed, counts = run([self.root], self.root, cache=cache)
            self.assertEqual(resumed, folder)
            self.assertEqual(first.stat().st_mtime_ns, original)
            self.assertEqual(counts["error"], 0)
            self.assertEqual(len(list(folder.glob("*.jpg"))), 2)
            self.assertEqual(json.loads((folder/"report.json").read_text())["counts"]["remaining"], 0)

    def test_modified_input_and_corruption(self):
        with open_cache(self.root) as cache:
            files, _ = self.scan(cache)
            Image.new("RGB", (80, 90), "blue").save(self.root / "large.png")
            with patch("photos.decode", wraps=decode) as reads:
                self.scan(cache)
                self.assertEqual(reads.call_count, 1)
            cache.staged(self.root / "large.png").write_bytes(b"bad")
            folder, counts = run([self.root], self.root, cache=cache)
            self.assertEqual(counts["error"], 0)
            with Image.open(folder / "large.jpg") as out:
                self.assertEqual(out.size, (80, 90))
            (folder / "large.jpg").write_bytes(b"user changes")
            other, counts = run([self.root], self.root, cache=cache)
            self.assertEqual((folder / "large.jpg").read_bytes(), b"user changes")
            with Image.open(other / "large.jpg") as out:
                self.assertEqual(out.size, (80, 90))

    def test_external_volume_copy(self):
        with open_cache(self.root) as cache:
            files, _ = self.scan(cache)
            replace = Path.replace

            def cross_device(path, target):
                if path.suffix == ".blob":
                    raise OSError(errno.EXDEV, "different device")
                return replace(path, target)

            with patch.object(Path, "replace", cross_device):
                folder, counts = run([], self.root, scan=(files, []), cache=cache)
            self.assertEqual(counts["error"], 0)
            self.assertEqual(len(list(folder.glob("*.jpg"))), 2)
            self.assertEqual(len(list(cache.root.glob("*.blob"))), 0)

    def test_exclusive_cache_and_missing_volume(self):
        with open_cache(self.root), self.assertRaises(RuntimeError), open_cache(self.root):
            self.fail()
        with self.assertRaises(FileNotFoundError), open_cache(self.root / "missing"):
            self.fail()

    def test_clear_only_private_files(self):
        with open_cache(self.root) as cache:
            folder, counts = run([self.root], self.root, cache=cache)
            extra = self.root / "other.png"
            Image.new("RGB", (44, 44), "pink").save(extra)
            self.scan(cache)
            self.assertTrue(cache.staged(extra).exists())
            unrelated = cache.root / "notes.txt"
            unrelated.write_text("test")
            cache.clear()
            self.assertFalse(cache.staged(extra).exists())
            self.assertIsNone(cache.get(extra))
            self.assertTrue(unrelated.exists())
            self.assertTrue(extra.exists())
            self.assertEqual(len(list(folder.glob("*.jpg"))), counts["exported"])

    def test_disk_full_does_not_discard_progress(self):
        with open_cache(self.root) as cache:
            with patch("photo_cache.check_space", side_effect=[None, CacheFull("full")]):
                with self.assertRaises(CacheFull):
                    run([self.root], self.root, workers=1, cache=cache)
            with patch("photos.decode", wraps=decode) as reads:
                folder, counts = run([self.root], self.root, cache=cache)
                self.assertEqual(reads.call_count, 2)
                self.assertEqual(counts["exported"], 2)
