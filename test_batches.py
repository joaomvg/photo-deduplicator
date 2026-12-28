import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from app import Window, Export
from batches import BatchDialog, load_queue
from test_similarity import fixtures


class BatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.window = Window()
        self.addCleanup(self.window.close)
        self.window.settings = QSettings(str(self.root / "test.ini"), QSettings.Format.IniFormat)
        self.window.destination = self.root / "output"
        self.window.cache_parent = self.root
        self.folders = [self.root / name for name in ("summer", "winter")]
        for path in self.folders:
            path.mkdir()
            fixtures(path)
        self.dialog = BatchDialog(self.window)

    def run_queue(self):
        self.window.start_or_stop(queued=True)
        deadline = time.monotonic() + 10
        while self.window.job and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.01)
        self.assertIsNone(self.window.job)
        return load_queue(self.window.settings)

    def test_separate_batches_and_missing_sources(self):
        empty = self.root / "empty"
        empty.mkdir()
        self.dialog.enqueue([empty, self.root / "missing", *self.folders], True)
        batches = self.run_queue()
        self.assertEqual(len(batches), 4)
        self.assertFalse(batches[0].output)
        self.assertFalse(batches[1].output)
        self.assertNotEqual(batches[2].output, batches[3].output)
        for batch in batches[2:]:
            path = Path(batch.output)
            self.assertTrue((path / "large.jpg").exists(), self.window.status.text())
            self.assertIn("Using recommendations", (path / "activity.log").read_text())
        self.assertFalse(list(self.root.rglob("stage-*.blob")))
        self.assertFalse(self.window.action.isEnabled())
        reopened = BatchDialog(self.window)
        reopened.clear_finished()
        self.assertEqual(len(load_queue(self.window.settings)), 2)
        self.assertTrue(Path(batches[2].output).is_dir())

    def test_combined_sources(self):
        self.window.add(self.folders)
        dialog = BatchDialog(self.window)
        dialog.combined.click()
        dialog.combined.click()
        batch, = self.run_queue()
        self.assertEqual(len(batch.sources), 2)
        self.assertEqual(len(list(Path(batch.output).glob("*.jpg"))), 1)

    def test_stop_and_resume(self):
        self.dialog.enqueue(self.folders, True)
        original = Export.export

        def stop_after_first(worker, log, cache):
            result = original(worker, log, cache)
            worker.requestInterruption()
            return result

        with patch.object(Export, "export", stop_after_first):
            first, second = self.run_queue()
        self.assertTrue(first.output)
        self.assertFalse(second.output)
        done, resumed = self.run_queue()
        self.assertEqual(done.output, first.output)
        self.assertTrue(resumed.output)
        self.assertEqual(len(list(self.window.destination.iterdir())), 2)
