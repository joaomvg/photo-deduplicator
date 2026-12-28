"""Non-destructive, local photo export. Also usable as a command-line tool."""
import argparse
import errno
import sqlite3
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
from faces import FaceScan, MODES, VERSION
from similarity import group_matches
from photo_cache import DEFAULT_PARENT, CACHE_DIR, CacheFull, open_cache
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
                if MARKER in names or Path(parent).name == CACHE_DIR:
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
        except (CacheFull, sqlite3.Error):
            raise
        except Exception as error:
            if isinstance(error, OSError) and error.errno == errno.ENOSPC:
                raise CacheFull("Cache drive full. Free space and rerun to resume.") from error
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


def prepare_photo(path):
    image, profile, metadata = decode(path)
    return image, profile, metadata, fingerprint(image, profile), target_size(*image.size)


def scan_files(sources, cancelled, log):
    log("Scanning folders for supported images…")
    files, errors = collect(sources, cancelled)
    for error in errors:
        log(f"Scan error — {error['source']} — {error['detail']}")
    if not cancelled():
        log(f"Found {len(files)} image files")
    return files, errors


def analyze(sources, limit, progress, cancelled, *, workers=None, log=lambda _: None,
            grouping=None, cache=None, faces=None):
    if cache is None:
        with tempfile.TemporaryDirectory() as temp, open_cache(temp) as scratch:
            return analyze(sources, limit, progress, cancelled, workers=workers, log=log,
                           grouping=grouping, cache=scratch, faces=faces)
    files, errors = scan_files(sources, cancelled, log)
    if cancelled():
        return [], [], []
    log(f"Analyzing photos and saving resized copies in {cache.root}")
    unique = {}
    paths = []
    reused = 0

    def index(path):
        row, hit = cache.index(path, prepare_photo)
        scores, cached = cache.face_scores(path, row["fingerprint"], VERSION, faces.detect) if faces else (None, False)
        return row, hit, scores, cached

    if faces:
        log(f"Local YuNet face detection — {MODES[faces.mode]} at {faces.confidence:.2f}")

    tasks = measured_work("Analysis", files, index, cancelled, workers, log)
    for i, (path, result, error) in enumerate(tasks):
        progress(i, len(files), path.name)
        if error is not None:
            errors.append(dict(source=str(path), status="error", detail=error))
            stage = "Analysis" if limit else "Export"
            log(f"{stage} error — {path.name} — {error}")
            continue
        row, hit, scores, cached = result
        reused += hit
        paths.append(path)
        if faces:
            count = faces.record(path, scores)
            log(f"{path.name} — {count} faces detected" + (" (cached)" if cached else ""))
            if path in faces.filtered:
                continue
        key = row["fingerprint"]
        if key in unique:
            unique[key].copies.append(path)
            log(f"Exact duplicate — {path.name} matches {unique[key].path.name}")
        else:
            candidate = cache.candidate(row)
            unique[key] = candidate
            w, h = candidate.size
            action = "Reused" if hit else "Cached"
            log(f"{action} {i+1}/{len(files)} — {path.name} ({w} × {h})")
    if cancelled():
        log("Stopped. Completed analysis is saved in the cache.")
        return [], [], []
    log(f"Indexed {len(paths)} files — {reused} reused, {len(paths)-reused} newly cached")
    if faces:
        log(f"Face detection complete — {len(faces.filtered)} of {len(paths)} photos filtered out")
    if not limit:
        return paths, errors, []
    log(f"Grouping {len(unique)} unique photos by visual similarity")
    if grouping:
        grouping(0, len(unique))

    def group_progress(done, total):
        if grouping:
            grouping(done, total)
        if total >= 100:
            log(f"Grouping — checked {done} of {total} unique photos")

    candidates = list(unique.values())
    meter = CpuMeter()
    groups = group_matches(candidates, limit, cancelled, group_progress)
    if candidates:
        log(f"Grouping — average CPU use: {meter.sample():.2f} cores")
    if not cancelled():
        log(f"Grouping finished — groups to review: {len(groups)}")
        for number, group in enumerate(groups, 1):
            log(f"Group {number} — {len(group)} versions, recommended {group[0].path.name}")
    return paths, errors, groups


def outcome(path, record):
    status = record["status"]
    if status == "error":
        return f"Export error — {path.name} — {record['detail']}"
    if status == "filtered":
        return f"Skipped by face filter — {path.name}"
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
        *, scan=None, skipped=None, settings=None, workers=None, log=lambda _: None, cache=None, faces=None):
    if cache is None:
        # Keep standalone library calls self-contained. Desktop and CLI pass a durable cache.
        with tempfile.TemporaryDirectory() as temp, open_cache(temp) as scratch:
            selected = sources if scan is None else scan[0]
            paths, errors, _ = analyze(selected, 0, lambda *_: None, cancelled,
                                       workers=workers, log=log, cache=scratch, faces=faces)
            if scan is not None:
                errors.extend(scan[1])
            return run([], destination, progress, cancelled, scan=(paths, errors),
                       skipped=skipped, settings=settings, workers=workers, log=log, cache=scratch, faces=faces)
    if scan is None:
        paths, errors, _ = analyze(sources, 0, lambda *_: None, cancelled,
                                   workers=workers, log=log, cache=cache, faces=faces)
        scan = paths, errors
    files, errors = scan
    records = list(errors)
    skipped = skipped or {}
    settings = dict(settings or {"mode": "Exact"})
    if faces:
        settings.update(faces=faces.mode, confidence=faces.confidence, detector=VERSION)
        if any(path not in faces.results for path in files):
            raise ValueError("Run face analysis before exporting this selection.")
    if cancelled():
        log("Cancelled before export. Completed analysis is saved.")
        return None, Counter()
    if not files and not records:
        raise ValueError("No supported photos found in this selection.")
    parent = Path(destination).expanduser().resolve()
    if parent.is_relative_to(cache.root):
        raise ValueError("Choose an output folder outside the private cache.")
    parent.mkdir(parents=True, exist_ok=True)
    name = datetime.now().strftime("Photos 1MP %Y-%m-%d %H-%M-%S-%f")
    job, folder, resumed = cache.begin(parent, files, skipped, settings, name)
    log(f"{'Resuming export' if resumed else 'Exporting'} to {folder}")
    meter = CpuMeter()
    # Among pixel-identical files prefer the one containing an original EXIF date.
    preferred = {}
    for path in files:
        if path not in skipped and not (faces and path in faces.filtered):
            row = cache.get(path)
            key = row["fingerprint"]
            if key not in preferred or (row["dated"] and not preferred[key][1]):
                preferred[key] = (path, row["dated"])
    seen = {}
    counts = Counter(item["status"] for item in records)
    remaining = len(files)
    for i, path in enumerate(files):
        if cancelled():
            break
        progress(i, len(files), path.name, counts.copy())
        try:
            if faces and path in faces.filtered:
                record = dict(status="filtered")
            elif path in skipped:
                record = dict(status="similar", kept_source=str(skipped[path]))
            else:
                row = cache.get(path)
                key = row["fingerprint"]
                if key in seen:
                    record = dict(status="duplicate", output=seen[key])
                else:
                    best, dated = preferred[key]
                    chosen = cache.get(best) if best != path else row
                    output = cache.publish(job, folder, path, chosen, prepare_photo)
                    original = (row["width"], row["height"])
                    record = dict(status="exported", output=output, size=target_size(*original),
                                  original_size=original, dated=bool(dated))
                    if best != path:
                        record["date_source"] = str(best)
                    seen[key] = output
        except (CacheFull, sqlite3.Error):
            raise
        except Exception as error:
            if isinstance(error, OSError) and error.errno == errno.ENOSPC:
                raise CacheFull("Output drive full. Free space and rerun to resume.") from error
            record = dict(status="error", detail=str(error))
        if faces:
            record.update(faces.results[path])
        record["source"] = str(path)
        records.append(record)
        remaining -= 1
        counts[record["status"]] += 1
        log(outcome(path, record))
    counts["remaining"] = remaining
    report = dict(counts=counts, photos=records, settings=settings)
    with tempfile.NamedTemporaryFile(dir=folder, mode="w", encoding="utf-8", delete=False) as stream:
        temp = Path(stream.name)
        try:
            json.dump(report, stream, indent=2, ensure_ascii=False)
            stream.close()
            temp.replace(folder / "report.json")
        finally:
            temp.unlink(missing_ok=True)
    log(f"Export — average CPU use: {meter.sample():.2f} cores")
    if not remaining and counts["error"] == len(errors):
        cache.finish(job, files)
        log("Temporary copies cleared. The index and small previews remain for future runs.")
    else:
        log("Export checkpoint saved. Repeat the same selection and settings to resume.")
    state = f"Stopped with {remaining} remaining" if remaining else "Complete"
    filtered = f", filtered: {counts['filtered']}" if faces else ""
    log(f"{state} — saved: {counts['exported']}, exact duplicates: {counts['duplicate']}, "
        f"skipped after review: {counts['similar']}{filtered}, errors: {counts['error']}")
    return folder, counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", nargs="+", type=Path)
    parser.add_argument("-o", "--output", required=True, type=Path)
    parser.add_argument("--workers", type=int, choices=range(1, 5),
                        help="Parallel photo workers (default: up to four)")
    parser.add_argument("--cache", type=Path, help="Existing folder for checkpoints and resized copies")
    parser.add_argument("--faces", choices=MODES, default="off", help="group requires two or more faces")
    parser.add_argument("--confidence", type=float, default=.75, help="YuNet threshold (0.50 to 1)")
    args = parser.parse_args()
    if not .5 <= args.confidence <= 1:
        parser.error("--confidence must be between 0.50 and 1")
    faces = FaceScan(args.faces, args.confidence) if args.faces != "off" else None
    if args.cache is None:
        DEFAULT_PARENT.mkdir(parents=True, exist_ok=True)
    with activity_log(lambda line: print(line, flush=True)) as (log, save), open_cache(args.cache or DEFAULT_PARENT) as cache:
        folder, counts = run(args.sources, args.output, workers=args.workers, log=log, cache=cache, faces=faces)
        save(folder)
    raise SystemExit(1 if counts["error"] else 0)
