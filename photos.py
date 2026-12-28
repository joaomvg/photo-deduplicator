"""Non-destructive, local photo export. Also usable as a command-line tool."""
import argparse
import hashlib
import json
import math
import os
import tempfile
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageOps
from similarity import describe, group_matches
from activity import activity_log, CpuMeter, cpu_count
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
    size = image.size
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


def worker_count(total, workers=None):
    if workers is None:
        workers = min(4, cpu_count())
    if workers < 1:
        raise ValueError("Worker count must be positive")
    return min(total, workers)


def ordered_work(paths, operation, cancelled, workers=None):
    """Run at most one outstanding task per worker, yielding in source order."""
    if not paths or cancelled():
        return
    workers = worker_count(len(paths), workers)

    def attempt(path):
        try:
            return operation(path), None
        except Exception as error:
            # Do not keep tracebacks holding full-size images in the queue.
            return None, str(error)

    if workers == 1:
        for path in paths:
            if cancelled():
                break
            yield path, *attempt(path)
        return

    queue = deque()
    remaining = iter(paths)
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="photos") as pool:
        def submit_next():
            path = next(remaining, None)
            if path is not None:
                queue.append((path, pool.submit(attempt, path)))

        try:
            for _ in range(workers):
                submit_next()
            while queue and not cancelled():
                path, future = queue.popleft()
                result = future.result()
                if cancelled():
                    break
                submit_next()
                yield path, *result
        finally:
            for _, future in queue:
                future.cancel()


def measured_work(stage, files, operation, cancelled, workers, log):
    if not files:
        return
    count = worker_count(len(files), workers)
    log(f"{stage} — photo workers: {count} · logical CPUs available: {cpu_count()}")
    meter = CpuMeter()
    yield from ordered_work(files, operation, cancelled, count)
    log(f"{stage} — average CPU use: {meter.sample():.2f} cores")


def analyze_photo(path):
    image, profile, _ = decode(path)
    try:
        return fingerprint(image, profile), describe(path, image)
    finally:
        image.close()


def scan_files(sources, cancelled, log):
    log("Scanning folders for supported images…")
    files, errors = collect(sources, cancelled)
    for error in errors:
        log(f"Scan error — {error['source']} — {error['detail']}")
    if not cancelled():
        log(f"Found {len(files)} image files")
    return files, errors


def analyze(sources, limit, progress, cancelled, *, workers=None, log=lambda _: None, grouping=None):
    files, errors = scan_files(sources, cancelled, log)
    if cancelled():
        return [], [], []
    log("Analyzing photos — comparing pixels, color, structure and sharpness")
    unique = {}
    tasks = measured_work("Analysis", files, analyze_photo, cancelled, workers, log)
    for i, (path, result, error) in enumerate(tasks):
        progress(i, len(files), path.name)
        if error is not None:
            errors.append(dict(source=str(path), status="error", detail=error))
            log(f"Analysis error — {path.name} — {error}")
            continue
        key, candidate = result
        if key in unique:
            unique[key].copies.append(path)
            log(f"Exact duplicate — {path.name} matches {unique[key].path.name}")
        else:
            unique[key] = candidate
            w, h = candidate.size
            log(f"Analyzed {i+1}/{len(files)} — {path.name} ({w} × {h})")
    if cancelled():
        return [], [], []
    log(f"Grouping {len(unique)} unique photos by visual similarity")
    if grouping:
        grouping(0, len(unique))

    def group_progress(done, total):
        if grouping:
            grouping(done, total)
        if total >= 100:
            log(f"Grouping — checked {done} of {total} unique photos")

    candidates = list(unique.values())
    paths = sorted(p for item in candidates for p in [item.path, *item.copies])
    meter = CpuMeter()
    groups = group_matches(candidates, limit, cancelled, group_progress)
    if candidates:
        log(f"Grouping — average CPU use: {meter.sample():.2f} cores")
    if not cancelled():
        log(f"Grouping finished — groups to review: {len(groups)}")
        for number, group in enumerate(groups, 1):
            log(f"Group {number} — {len(group)} versions, recommended {group[0].path.name}")
    return paths, errors, groups


def prepare_export(path):
    image, profile, metadata = decode(path)
    key = fingerprint(image, profile)
    original_size = image.size
    size = target_size(*original_size)
    if size != original_size:
        image = image.resize(size, Image.Resampling.LANCZOS)
    return key, image, profile, metadata, original_size


def process(path, folder, seen, prepared):
    key, image, profile, metadata, original_size = prepared
    alpha = image.mode == "RGBA"
    if key in seen:
        kept = seen[key]
        # Prefer the copy carrying the capture date if only one has it.
        if metadata and not kept["dated"]:
            output = folder / kept["output"]
            stream = tempfile.NamedTemporaryFile(dir=folder, delete=False)
            temp = Path(stream.name)
            try:
                with stream:
                    image.save(stream, format="PNG" if alpha else "JPEG",
                                 quality=92, icc_profile=profile, exif=metadata)
                temp.replace(output)
            finally:
                temp.unlink(missing_ok=True)
            kept["dated"] = True
            kept["date_source"] = str(path)
        return dict(status="duplicate", output=kept["output"])
    name, size = save_photo(image, folder, path.stem, profile, metadata)
    record = dict(status="exported", output=name, size=size, original_size=original_size, dated=bool(metadata))
    seen[key] = record
    return record


def outcome(path, record):
    status = record["status"]
    if status == "error":
        return f"Export error — {path.name} — {record['detail']}"
    if status == "similar":
        return f"Skipped after review — {path.name} (selected {Path(record['kept_source']).name})"
    if status == "duplicate":
        return f"Exact duplicate — {path.name} shares {record['output']}"
    w, h = record["size"]
    old_w, old_h = record["original_size"]
    dimensions = f"{w} × {h}"
    if (w, h) != (old_w, old_h):
        dimensions = f"resized from {old_w} × {old_h} to {dimensions}"
    return f"Saved {path.name} → {record['output']} ({dimensions})"


def run(sources, destination, progress=lambda *args: None, cancelled=lambda: False,
        *, scan=None, skipped=None, settings=None, workers=None, log=lambda _: None):
    files, records = scan_files(sources, cancelled, log) if scan is None else scan
    records = list(records)
    skipped = skipped or {}
    if cancelled():
        log("Cancelled before export. No files written.")
        return None, Counter()
    if not files and not records:
        raise ValueError("No supported photos found in this selection.")
    parent = Path(destination).expanduser().resolve()
    parent.mkdir(parents=True, exist_ok=True)
    name = datetime.now().strftime("Photos 1MP %Y-%m-%d %H-%M-%S-%f")
    folder = parent / name
    folder.mkdir()
    (folder / MARKER).touch()
    log(f"Exporting to {folder}")
    if scan is None:
        log("Checking exact duplicates and resizing photos")
    else:
        log("Resizing selected photos and saving copies")
    seen = {}
    counts = Counter(item["status"] for item in records)
    remaining = len(files)

    def prepare(path):
        return None if path in skipped else prepare_export(path)

    # Only the coordinator writes files and changes the duplicate index.
    tasks = measured_work("Export", files, prepare, cancelled, workers, log)
    for i, (path, prepared, error) in enumerate(tasks):
        progress(i, len(files), path.name, counts.copy())
        try:
            if error is not None:
                record = dict(status="error", detail=error)
            elif path in skipped:
                record = dict(status="similar", kept_source=str(skipped[path]))
            else:
                record = process(path, folder, seen, prepared)
        except Exception as error:
            record = dict(status="error", detail=str(error))
        record["source"] = str(path)
        records.append(record)
        remaining -= 1
        counts[record["status"]] += 1
        log(outcome(path, record))
    counts["remaining"] = remaining
    report = dict(counts=counts, photos=records, settings=settings or {"mode": "Exact"})
    (folder / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    state = f"Stopped with {remaining} remaining" if remaining else "Complete"
    log(f"{state} — saved: {counts['exported']}, exact duplicates: {counts['duplicate']}, "
        f"skipped after review: {counts['similar']}, errors: {counts['error']}")
    return folder, counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", nargs="+", type=Path)
    parser.add_argument("-o", "--output", required=True, type=Path)
    parser.add_argument("--workers", type=int, choices=range(1, 5),
                        help="Parallel photo workers (default: up to four)")
    args = parser.parse_args()
    with activity_log(lambda line: print(line, flush=True)) as (log, save):
        folder, counts = run(args.sources, args.output, workers=args.workers, log=log)
        save(folder)
    raise SystemExit(1 if counts["error"] else 0)
