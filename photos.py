"""Non-destructive, local photo export. Also usable as a command-line tool."""
import argparse
import hashlib
import json
import math
import os
import tempfile
from collections import Counter
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageOps
from similarity import describe, group_matches
from pillow_heif import register_heif_opener

register_heif_opener()
EXTENSIONS = {".jpg", ".jpeg", ".jfif", ".png", ".heic", ".heif", ".webp",
              ".bmp", ".tif", ".tiff", ".avif"}
MARKER = ".photo-deduplicator-export"


def target_size(width, height):
    scale = min(1.0, math.sqrt(1_000_000 / (width * height)))
    return max(1, round(width * scale)), max(1, round(height * scale))


def collect(sources, cancelled):
    files = set()
    errors = []

    def unreadable(error):
        errors.append(dict(source=error.filename, status="error", detail=str(error)))

    for entry in sources:
        path = Path(entry).expanduser().resolve()
        if path.is_file():
            if path.suffix.lower() in EXTENSIONS:
                files.add(path)
            else:
                errors.append(dict(source=str(path), status="error", detail="Unsupported format"))
        elif path.is_dir():
            for parent, dirs, names in os.walk(path, onerror=unreadable):
                if cancelled():
                    return [], errors
                if MARKER in names:
                    dirs.clear()
                    continue
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                for name in names:
                    item = Path(parent, name)
                    if (not name.startswith(".") and item.suffix.lower() in EXTENSIONS
                            and not item.is_symlink() and item.is_file()):
                        files.add(item)
        else:
            errors.append(dict(source=str(path), status="error", detail="Source unavailable"))
    return sorted(files), errors


def fingerprint(image, profile):
    # Hash before resizing. Bound temporary allocations even for large originals.
    key = hashlib.sha256(f"{image.mode}:{image.size}".encode())
    key.update(hashlib.sha256(profile or b"").digest())
    for y in range(0, image.height, 256):
        key.update(image.crop((0, y, image.width, min(y + 256, image.height))).tobytes())
    return key.digest()


def capture_metadata(image):
    exif = image.getexif()
    nested = exif.get_ifd(0x8769)
    tags = {tag: nested.get(tag) or exif.get(tag) for tag in (36867, 36881, 37521)}
    if not tags[36867]:
        return b""
    result = Image.Exif()
    result[0x8769] = {k: v for k, v in tags.items() if v}
    return result.tobytes()


def save_photo(image, folder, stem, profile, metadata):
    size = target_size(*image.size)
    if size != image.size:
        image = image.resize(size, Image.Resampling.LANCZOS)
    transparent = image.mode == "RGBA"
    suffix = ".png" if transparent else ".jpg"
    # Exclusive creation also handles case-insensitive volumes and equal basenames.
    stem = stem[:56]
    number = 1
    while True:
        name = stem if number == 1 else f"{stem} ({number})"
        path = folder / (name + suffix)
        try:
            stream = path.open("xb")
            break
        except FileExistsError:
            number += 1
    try:
        with stream:
            image.save(stream, format="PNG" if transparent else "JPEG",
                       quality=92, icc_profile=profile, exif=metadata)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return path.name, size


def decode(path):
    with Image.open(path) as source:
        if getattr(source, "is_animated", False) or getattr(source, "n_frames", 1) > 1:
            raise ValueError("Multi-frame image skipped")
        metadata = capture_metadata(source)
        profile = source.info.get("icc_profile") if source.mode in ("RGB", "RGBA") else None
        image = ImageOps.exif_transpose(source)
        if image.mode.startswith("I;16"):
            image = image.convert("I").point(lambda x: x * (1 / 257)).convert("L")
        alpha = "A" in image.getbands() or "transparency" in image.info
        mode = "RGBA" if alpha else "RGB"
        if image.mode != mode:
            image = image.convert(mode)
        return image, profile, metadata


def analyze(sources, limit, progress, cancelled):
    files, errors = collect(sources, cancelled)
    unique = {}
    for i, path in enumerate(files):
        if cancelled():
            return [], [], []
        progress(i, len(files), path.name)
        try:
            image, profile, _ = decode(path)
            key = fingerprint(image, profile)
            if key in unique:
                unique[key].copies.append(path)
            else:
                unique[key] = describe(path, image)
            del image
        except Exception as error:
            errors.append(dict(source=str(path), status="error", detail=str(error)))
    progress(len(files), len(files), "Grouping similar images…")
    candidates = list(unique.values())
    paths = sorted(p for item in candidates for p in [item.path, *item.copies])
    return paths, errors, group_matches(candidates, limit, cancelled)


def process(path, folder, seen):
    image, profile, metadata = decode(path)
    alpha = image.mode == "RGBA"
    key = fingerprint(image, profile)
    if key in seen:
        kept = seen[key]
        # Prefer the copy carrying the capture date if only one has it.
        if metadata and not kept["dated"]:
            output = folder / kept["output"]
            stream = tempfile.NamedTemporaryFile(dir=folder, delete=False)
            temp = Path(stream.name)
            try:
                with stream:
                    resized = image.resize(tuple(kept["size"]), Image.Resampling.LANCZOS)
                    resized.save(stream, format="PNG" if alpha else "JPEG",
                                 quality=92, icc_profile=profile, exif=metadata)
                temp.replace(output)
            finally:
                temp.unlink(missing_ok=True)
            kept["dated"] = True
            kept["date_source"] = str(path)
        return dict(status="duplicate", output=kept["output"])
    name, size = save_photo(image, folder, path.stem, profile, metadata)
    record = dict(status="exported", output=name, size=size, dated=bool(metadata))
    seen[key] = record
    return record


def run(sources, destination, progress=lambda *args: None, cancelled=lambda: False,
        *, scan=None, skipped=None, settings=None):
    files, records = collect(sources, cancelled) if scan is None else scan
    records = list(records)
    skipped = skipped or {}
    if cancelled():
        return None, Counter()
    if not files and not records:
        raise ValueError("No supported photos found in this selection.")
    parent = Path(destination).expanduser().resolve()
    parent.mkdir(parents=True, exist_ok=True)
    name = datetime.now().strftime("Photos 1MP %Y-%m-%d %H-%M-%S-%f")
    folder = parent / name
    folder.mkdir()
    (folder / MARKER).touch()
    seen = {}
    counts = Counter(item["status"] for item in records)
    remaining = len(files)
    for i, path in enumerate(files):
        if cancelled():
            break
        progress(i, len(files), path.name, counts.copy())
        try:
            if path in skipped:
                record = dict(status="similar", kept_source=str(skipped[path]))
            else:
                record = process(path, folder, seen)
        except Exception as error:
            record = dict(status="error", detail=str(error))
        record["source"] = str(path)
        records.append(record)
        remaining -= 1
        counts[record["status"]] += 1
    counts["remaining"] = remaining
    report = dict(counts=counts, photos=records, settings=settings or {"mode": "Exact"})
    (folder / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return folder, counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", nargs="+", type=Path)
    parser.add_argument("-o", "--output", required=True, type=Path)
    args = parser.parse_args()
    folder, counts = run(args.sources, args.output)
    print(folder)
    print(dict(counts))
    raise SystemExit(1 if counts["error"] else 0)
