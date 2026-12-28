import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer
from app import Window
from review import Review
from test_similarity import fixtures
from photos import analyze


class ReviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        fixtures(self.root)
        self.window = Window()
        self.window.destination = self.root
        self.window.cache_parent = self.root
        self.window.add([self.root])
        self.window.show()
        self.addCleanup(self.window.close)

    def wait(self, ready):
        deadline = time.monotonic() + 6
        while not ready() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.01)
        self.assertTrue(ready())

    def test_change_recommendation_and_revisit(self):
        _, _, groups = analyze([self.root], 10, lambda *args: None, lambda: False)
        review = Review(groups * 2, self.window)
        review.show()
        self.wait(lambda: review.loading == 0)
        first, second = review.items.values()
        self.assertFalse(first[0].pixmap().isNull())
        first[1].click()
        self.assertFalse(review.forward.isEnabled())
        second[1].click()
        review.forward.click()
        self.assertEqual(review.page, 1)
        review.all.click()
        review.back.click()
        self.wait(lambda: review.loading == 0)
        self.assertEqual(review.choices[0], {groups[0][1].path})
        self.assertEqual(len(review.choices[1]), 2)
        review.reject()

    def test_export_recommendations_without_loading_remaining_groups(self):
        _, _, groups = analyze([self.root], 10, lambda *args: None, lambda: False)
        review = Review(groups * 100, self.window)
        review.show()
        self.wait(lambda: review.loading == 0)
        review.recommended.click()
        self.assertEqual(review.result(), Review.DialogCode.Accepted)
        self.assertEqual(review.page, 0)
        self.assertEqual(review.choices, [{groups[0][0].path}] * 100)

    def test_bulk_export_keeps_changes_and_fills_empty_later_group(self):
        _, _, groups = analyze([self.root], 10, lambda *args: None, lambda: False)
        review = Review(groups * 4, self.window)
        review.show()
        self.wait(lambda: review.loading == 0)
        review.all.click()
        review.forward.click()
        self.wait(lambda: review.loading == 0)
        first, second = [photo.path for photo in groups[0]]
        review.items[first][1].click()
        self.assertFalse(review.recommended.isEnabled())
        review.items[second][1].click()
        review.forward.click()
        self.wait(lambda: review.loading == 0)
        review.items[first][1].click()
        review.back.click()
        self.wait(lambda: review.loading == 0)
        review.recommended.click()
        self.assertEqual(review.result(), Review.DialogCode.Accepted)
        self.assertEqual(review.choices, [{first, second}, {second}, {first}, {first}])

    def test_cancel_before_export(self):
        def cancel():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, Review):
                dialog.cancel.click()
            elif self.window.job:
                QTimer.singleShot(30, cancel)
        self.assertEqual(self.window.mode.currentText(), "Balanced")
        self.window.action.click()
        QTimer.singleShot(30, cancel)
        self.wait(lambda: self.window.job is None)
        self.assertIn("Cancelled", self.window.status.text())
        self.assertFalse(list(self.root.glob("Photos 1MP*")))

    def test_activity_log_includes_review_and_export(self):
        def accept():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, Review) and dialog.forward.isEnabled():
                dialog.forward.click()
            elif self.window.job:
                QTimer.singleShot(30, accept)
        self.window.action.click()
        QTimer.singleShot(30, accept)
        self.wait(lambda: self.window.job is None)
        log = (self.window.output / "activity.log").read_text()
        self.assertEqual(self.window.activity.toPlainText(), log.rstrip())
        for message in ("Scanning", "Analyzing", "Exact duplicate", "Grouping",
                        "recommended", "selected", "Skipped after review",
                        "resized from", "Complete"):
            self.assertIn(message, log)

    def test_exact_activity_log_reports_errors(self):
        (self.root / "bad.jpg").write_bytes(b"bad")
        self.window.mode.setCurrentText("Exact")
        self.window.action.click()
        self.wait(lambda: self.window.job is None)
        log = (self.window.output / "activity.log").read_text()
        self.assertIn("Export error — bad.jpg", log)
        self.assertIn("errors: 1", log)
        self.assertNotIn("Grouping", log)
