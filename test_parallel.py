from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event
import unittest

from photos import analyze, ordered_work, run
from test_similarity import fixtures


class ParallelTest(unittest.TestCase):
    def test_overlap_with_ordered_results(self):
        both = Barrier(2, timeout=5)
        second_done = Event()

        def work(i):
            both.wait()
            if i == 0:
                self.assertTrue(second_done.wait(5))
            else:
                second_done.set()
            return i

        results = list(ordered_work([0, 1], work, lambda: False, 2))
        self.assertEqual(results, [(0, 0, None), (1, 1, None)])

    def test_stop_bounds_queued_work(self):
        started = []
        stop = Event()
        for path, _, _ in ordered_work(range(100), started.append, stop.is_set, 2):
            self.assertEqual(path, 0)
            stop.set()
        self.assertLessEqual(len(started), 3)

    def test_serial_and_parallel_results_match(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            fixtures(root)
            (root / "broken.jpg").write_bytes(b"bad")
            def compare(workers):
                scan = analyze([root], 10, lambda *args: None, lambda: False, workers=workers)
                folder, counts = run([root], root, workers=workers)
                return scan, counts, {p.name: p.read_bytes() for p in folder.iterdir()}
            serial = compare(1)
            self.assertEqual(serial[1]["error"], 1)
            self.assertEqual(serial, compare(4))
