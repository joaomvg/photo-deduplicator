import tempfile
import unittest
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageEnhance
from photos import analyze, run
from similarity import describe, exclusions, group_matches, PRESETS


def sample():
    image = Image.new("RGB", (1600, 1000), "#87bbcb")
    draw = ImageDraw.Draw(image)
    draw.ellipse((1115, 120, 1395, 400), fill="#ffe2a0")
    draw.polygon([(0, 256), (427, 510), (973, 404), (1599, 630), (1599,999), (0,999)], fill="#256055")
    for x in range(50, 600, 60):
        draw.rectangle((x, 600, x+20, 850), fill="#ba6954")
    return image


def fixtures(path):
    im = sample()
    im.save(path / "large.png")
    small = im.resize((800, 500))
    small.save(path / "small.jpg", quality=70)
    (path / "copy.jpg").write_bytes((path / "small.jpg").read_bytes())


class SimilarityTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        fixtures(self.root)
        self.files, self.errors, self.groups = analyze([self.root], 10, lambda *args: None, lambda: False)

    def test_recommend_large_and_skip_all_copies(self):
        self.assertEqual(len(self.groups), 1)
        group, = self.groups
        self.assertEqual(group[0].path.name, "large.png")
        skipped = exclusions(self.groups, [{group[0].path}])
        folder, counts = run([], self.root, scan=(self.files,self.errors), skipped=skipped)
        self.assertEqual(counts["similar"], 2)
        self.assertEqual(counts["exported"], 1)
        self.assertTrue((folder / "large.jpg").exists())
        self.assertTrue((self.root / "small.jpg").exists())

    def test_keep_both_and_exact_dedup(self):
        skipped = exclusions(self.groups, [{p.path for p in self.groups[0]}])
        _, counts = run([], self.root, scan=(self.files,self.errors), skipped=skipped)
        self.assertEqual(counts["exported"], 2)
        self.assertEqual(counts["duplicate"], 1)
        with self.assertRaises(ValueError):
            exclusions(self.groups, [set()])

    def test_sharpness_and_brightness(self):
        im = sample()
        best = describe("original", im)
        soft = describe("soft", im.filter(ImageFilter.GaussianBlur(radius=4)))
        lighter = describe("light", ImageEnhance.Brightness(im).enhance(1.05))
        self.assertGreater(best.quality, soft.quality)
        self.assertTrue(best.matches(lighter, 10))
        self.assertTrue(best.matches(soft, 10))

    def test_color_and_sensitivity(self):
        a,b = [describe(color, Image.new("RGB",(200,200),color)) for color in ("red","blue")]
        self.assertFalse(a.matches(b, 16))
        b.colors = a.colors
        b.signature = a.signature ^ 255
        self.assertFalse(group_matches([a,b], PRESETS["Conservative"]))
        self.assertTrue(group_matches([a,b], PRESETS["Balanced"]))

    def test_borderline_background_shift(self):
        # Distances measured on the two glass photos. Keep private files out of tests.
        from similarity import Candidate
        a = Candidate(Path("a"), (600, 800), 0, bytes([80])*192, 10, center_signature=0)
        b = Candidate(Path("b"), (600, 800), (1<<12)-1, bytes([97])*192, 10,
                      center_signature=(1<<8)-1)
        self.assertFalse(a.matches(b, PRESETS["Conservative"]))
        self.assertFalse(a.matches(b, 9))
        self.assertEqual(group_matches([a,b], PRESETS["Balanced"]), [[a,b]])
        b.center_signature = (1<<12)-1
        self.assertFalse(a.matches(b, 10))
        b.center_signature = None
        self.assertFalse(a.matches(b, 10))
        b.center_signature = 0
        b.signature = (1<<16)-1
        self.assertFalse(a.matches(b, 10))
        b.signature = (1<<12)-1
        b.colors = bytes([180])*192
        self.assertFalse(a.matches(b, 10))

    def test_blank_center_is_not_evidence(self):
        im = Image.new("RGB", (240,240), "white")
        ImageDraw.Draw(im).rectangle((0,0,20,239), fill="red")
        self.assertIsNone(describe("blank", im).center_signature)
