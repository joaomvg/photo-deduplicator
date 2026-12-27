import json
import shutil
import tempfile
import unittest
from pathlib import Path
from PIL import Image
from photos import run, target_size


class PhotosTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_duplicates_orientation_date_and_no_overwrite(self):
        pic = Image.new("RGB", (2400, 1600), "blue")
        meta = Image.Exif()
        meta[274] = 6
        pic.save(self.root / "a.jpg", exif=meta)
        original = (self.root / "a.jpg").read_bytes()
        shutil.copyfile(self.root / "a.jpg", self.root / "b.jpg")
        date = "2021:05:04 03:02:01"
        meta[0x8769] = {36867: date}
        pic.save(self.root / "c.jpg", exif=meta)
        folder, counts = run([self.root], self.root)
        self.assertEqual(counts["duplicate"], 2)
        self.assertEqual(counts["exported"], 1)
        with Image.open(folder / "a.jpg") as out:
            self.assertEqual(out.size, (816, 1225))
            self.assertEqual(out.getexif().get_ifd(0x8769)[36867], date)
            self.assertNotIn(274, out.getexif())
        self.assertEqual(original, (self.root / "a.jpg").read_bytes())
        other, repeated = run([self.root], self.root)
        self.assertNotEqual(other, folder)
        self.assertEqual(repeated, counts)

    def test_collisions_small_transparency_and_errors(self):
        nested = self.root / "nested"
        nested.mkdir()
        Image.new("RGB", (80, 60), "red").save(self.root / "pic.png")
        Image.new("RGB", (80, 60), "orange").save(nested / "pic.bmp")
        Image.new("RGBA", (90, 50), (23, 55, 33, 99)).save(self.root / "alpha.png")
        (nested / "bad.jpg").write_bytes(b"bad")
        folder, counts = run([nested, self.root], self.root)
        self.assertEqual(counts["exported"], 3)
        self.assertEqual(counts["error"], 1)
        self.assertTrue((folder / "pic (2).jpg").exists())
        with Image.open(folder / "alpha.png") as out:
            self.assertEqual(out.size, (90, 50))
            self.assertEqual(out.getpixel((1, 1))[3], 99)
        self.assertEqual(len(json.loads((folder / "report.json").read_text())["photos"]), 4)

    def test_heic_and_exact_pixels(self):
        image = Image.new("RGB", (200, 200), "blue")
        image.save(self.root / "a.heic")
        image.save(self.root / "b.png")
        image.save(self.root / "c.bmp")
        image.putpixel((1, 1), (0, 0, 254))
        image.save(self.root / "d.png")
        folder, counts = run([self.root], self.root)
        self.assertEqual(counts["error"], 0)
        self.assertTrue((folder / "a.jpg").exists())
        self.assertGreaterEqual(counts["duplicate"], 1)
        self.assertGreaterEqual(counts["exported"], 2)

    def test_stop(self):
        for i in range(3):
            Image.new("RGB", (10, 10), (i, 0, 0)).save(self.root / f"{i}.png")
        stop = []
        folder, counts = run([self.root], self.root, lambda *args: stop.append(1), lambda: bool(stop))
        self.assertEqual(counts["remaining"], 2)
        self.assertEqual(counts["exported"], 1)
        self.assertTrue((folder / "report.json").exists())

    def test_dimensions(self):
        self.assertEqual(target_size(320, 480), (320, 480))
        self.assertEqual(target_size(4000, 4000), (1000, 1000))
        self.assertEqual(target_size(4000, 1000), (2000, 500))
