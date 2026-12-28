import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from faces import FaceScan, confirmed_scores
from photo_cache import open_cache
from photos import run, analyze


class FaceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.photo = self.root / "sample.png"
        Image.new("RGB", (240, 180), "white").save(self.photo)

    def test_real_detector_on_blank_photo(self):
        original = self.photo.read_bytes()
        folder, counts = run([self.photo], self.root, faces=FaceScan("with"))
        self.assertEqual(counts["filtered"], 1)
        self.assertEqual(counts["exported"], 0)
        record = json.loads((folder / "report.json").read_text())["photos"][0]
        self.assertEqual(record["face_count"], 0)
        self.assertEqual(original, self.photo.read_bytes())

    def test_two_views(self):
        box = (0, 0, .3, .3, .84)
        self.assertEqual(confirmed_scores([box], []), [])
        self.assertEqual(confirmed_scores([box], [(.01, 0, .3, .3, .72)]), [.84])
        self.assertEqual(confirmed_scores([], [(0, 0, .3, .3, .95)]), [.95])

    def test_cache_survives_threshold_and_filter_changes(self):
        with patch.object(FaceScan, "detect", return_value=[.92, .75]) as detect:
            for mode, threshold, saved in [("report", .75, 1), ("group", .75, 1),
                                           ("group", .8, 0), ("without", .8, 0),
                                           ("with", .8, 1)]:
                with open_cache(self.root) as cache:
                    folder, counts = run([self.photo], self.root, cache=cache,
                                         faces=FaceScan(mode, threshold))
                    self.assertEqual(counts["exported"], saved)
                    record = json.loads((folder / "report.json").read_text())["photos"][0]
                    self.assertEqual(record["face_count"], 2 if threshold == .75 else 1)
            detect.assert_called_once()
            with open_cache(self.root) as cache:
                cache.clear()
                run([self.photo], self.root, cache=cache, faces=FaceScan())
            self.assertEqual(detect.call_count, 2)

    def test_detection_failure_is_an_error(self):
        with patch.object(FaceScan, "detect", side_effect=ValueError("invalid preview")):
            _, counts = run([self.photo], self.root, faces=FaceScan("without"))
            self.assertEqual(counts["error"], 1)
            self.assertEqual(counts["exported"], 0)

    def test_filtered_photos_excluded_before_review(self):
        with patch("photos.group_matches", return_value=[]) as group:
            files, errors, _ = analyze([self.photo], 5, lambda *_: None, lambda: False,
                                       faces=FaceScan("with"))
            self.assertEqual(len(files), 1)
            self.assertFalse(errors)
            self.assertEqual(group.call_args.args[0], [])
