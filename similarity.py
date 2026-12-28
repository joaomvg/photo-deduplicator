"""Small perceptual fingerprints and review groups. No source files are modified."""
from dataclasses import dataclass, field
from math import cos, log2, pi
from statistics import median
from pathlib import Path

from PIL import Image, ImageFilter, ImageStat

PRESETS = {"Exact": 0, "Conservative": 4, "Balanced": 10, "Aggressive": 16}
# First eight cosine frequencies of a 32-sample signal.
BASIS = [[cos(pi * (x + .5) * k / 32) for x in range(32)] for k in range(8)]


def phash(gray):
    sample = gray.resize((32, 32), Image.Resampling.LANCZOS).tobytes()
    rows = [sample[i:i + 32] for i in range(0, 1024, 32)]
    cols = [[sum(map(float.__mul__, b, row)) for row in rows] for b in BASIS]
    coefficients = [round(sum(map(float.__mul__, b, col)), 6)
                    for b in BASIS for col in cols][1:]  # omit average brightness
    mid = median(coefficients)
    return sum(1 << bit for bit, value in enumerate(coefficients) if value > mid)


@dataclass
class Candidate:
    path: Path
    size: tuple
    signature: int
    colors: bytes
    sharpness: float
    copies: list = field(default_factory=list)
    center_signature: int | None = None

    @property
    def quality(self):
        # Diminishing returns for extra pixels, with an edge-detail preference.
        return log2(self.size[0] * self.size[1]) + 1.5 * log2(1 + self.sharpness)

    def match_distance(self, other, limit):
        """Return a ranking distance, or None when the pair fails a gate."""
        full = (self.signature ^ other.signature).bit_count()
        distance = full
        if full > limit:
            # Small viewpoint changes can move the background by several hash
            # bits. Require corroboration from the subject, never a crop alone.
            if (limit <= PRESETS["Conservative"] or full > limit + 4
                    or self.center_signature is None or other.center_signature is None):
                return None
            center = (self.center_signature ^ other.center_signature).bit_count()
            distance = (full + center) / 2
            if distance > limit:
                return None
        # Always compare color across the entire frame.
        delta = sum(abs(a - b) for a, b in zip(self.colors, other.colors))
        if delta > len(self.colors) * (12 + 2.5 * limit):
            return None
        return distance

    def matches(self, other, limit):
        return self.match_distance(other, limit) is not None


def describe(path, image):
    sample = image.copy() if max(image.size) <= 512 else image.resize(
        tuple(max(1, round(512 * n / max(image.size))) for n in image.size),
        Image.Resampling.LANCZOS)
    if sample.mode == "RGBA":
        bg = Image.new("RGB", sample.size, "white")
        bg.paste(sample, mask=sample.getchannel("A"))
        sample = bg
    gray = sample.convert("L")
    edges = gray.filter(ImageFilter.FIND_EDGES)
    if min(edges.size) > 2:
        edges = edges.crop((1, 1, edges.width - 1, edges.height - 1))
    sharpness = ImageStat.Stat(edges).rms[0]
    colors = sample.resize((8, 8), Image.Resampling.BOX).tobytes()
    # The central 60% of each dimension excludes peripheral distractions.
    dx, dy = round(gray.width * .2), round(gray.height * .2)
    center = gray.crop((dx, dy, gray.width - dx, gray.height - dy))
    # A blank center is not evidence that the subjects match.
    center_hash = phash(center) if ImageStat.Stat(center).stddev[0] >= 8 else None
    return Candidate(path, image.size, phash(gray), colors, sharpness,
                     center_signature=center_hash)


def group_matches(candidates, limit, cancelled=lambda: False, progress=None):
    # Compare directly with each group's strongest image, avoiding chains of
    # weak matches that would otherwise join unrelated scenes.
    groups = []
    total = len(candidates)
    interval = max(1, (total + 19) // 20)
    for i, photo in enumerate(sorted(candidates, key=lambda x: x.quality, reverse=True), 1):
        if cancelled():
            return []
        best = None
        distance = limit + 1
        for group in groups:
            key = group[0]
            diff = key.match_distance(photo, limit)
            if diff is not None and diff < distance:
                best, distance = group, diff
        if best is None:
            groups.append([photo])
        else:
            best.append(photo)
        if progress and (i == total or i % interval == 0):
            progress(i, total)
    return [g for g in groups if len(g) > 1]


def exclusions(groups, choices):
    skipped = {}
    for group, selected in zip(groups, choices, strict=True):
        keep = [photo.path for photo in group if photo.path in selected]
        if not keep:
            raise ValueError("Keep at least one photo in each group.")
        for photo in group:
            if photo.path not in selected:
                for path in [photo.path, *photo.copies]:
                    skipped[path] = keep[0]
    return skipped
