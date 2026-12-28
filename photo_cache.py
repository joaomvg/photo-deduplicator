"""Private, resumable working store. Only staged files are eligible for cleanup."""
import errno
import portalocker
import sys
import hashlib
import io
import json
import os
import sqlite3
import shutil
import re
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

from PIL import Image
from similarity import Candidate, describe

CACHE_DIR = ".photo-deduplicator-v1"
if sys.platform == "darwin":
    DEFAULT_PARENT = Path.home() / "Library" / "Caches" / "Photo Deduplicator"
elif os.name == "nt":
    DEFAULT_PARENT = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Photo Deduplicator"
else:
    DEFAULT_PARENT = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "photo-deduplicator"


class CacheFull(RuntimeError):
    """Stop the batch instead of treating every remaining file as unreadable."""


def check_space(folder, required):
    if shutil.disk_usage(folder).free < required + 128 * 1024**2:
        raise CacheFull(f"Low disk space at {folder}. Free space and retry. Completed analysis is saved.")


def version(path):
    stat = path.stat()
    return f"{stat.st_dev}:{stat.st_ino}:{stat.st_size}:{stat.st_mtime_ns}:{stat.st_ctime_ns}"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(image, profile, metadata):
    stream = io.BytesIO()
    image.save(stream, format="PNG" if image.mode == "RGBA" else "JPEG",
               quality=92, icc_profile=profile, exif=metadata)
    return stream.getvalue()


def preview_bytes(image):
    small = image.copy()
    small.thumbnail((820, 500))
    stream = io.BytesIO()
    small.save(stream, format="PNG" if small.mode == "RGBA" else "JPEG", quality=84)
    return stream.getvalue()


SCHEMA = """
CREATE TABLE IF NOT EXISTS photos (
    source TEXT PRIMARY KEY, version TEXT NOT NULL, fingerprint BLOB NOT NULL,
    width INTEGER, height INTEGER, signature INTEGER, center INTEGER,
    colors BLOB, sharpness REAL, dated INTEGER, suffix TEXT,
    checksum TEXT, previous TEXT, preview BLOB
);
CREATE TABLE IF NOT EXISTS face_results (
    fingerprint BLOB, detector TEXT, scores TEXT, PRIMARY KEY (fingerprint, detector)
);
CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, folder TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS saved (
    job TEXT, source TEXT, filename TEXT, checksum TEXT,
    PRIMARY KEY (job, source)
);
"""
FIELDS = ("source, version, fingerprint, width, height, signature, center, "
          "colors, sharpness, dated, suffix, checksum, previous")


@contextmanager
def open_cache(parent):
    parent = Path(parent).expanduser().resolve()
    if not parent.is_dir():
        raise FileNotFoundError(f"Cache drive or folder unavailable: {parent}")
    root = parent / CACHE_DIR
    if root.is_symlink():
        raise ValueError("Choose a cache folder without a linked cache directory.")
    root.mkdir(mode=0o700, exist_ok=True)
    with (root / "lock").open("a") as lock:
        try:
            portalocker.lock(lock, portalocker.LOCK_EX | portalocker.LOCK_NB)
        except portalocker.exceptions.LockException:
            raise RuntimeError("This cache is in use by another export.") from None
        db = sqlite3.connect(root / "index.sqlite3", check_same_thread=False)
        try:
            db.row_factory = sqlite3.Row
            db.executescript(SCHEMA)
            # Interrupted writes are never valid checkpoints.
            for partial in root.glob("stage-*.partial"):
                partial.unlink(missing_ok=True)
            yield PhotoCache(root, db)
        finally:
            db.close()


class PhotoCache:
    def __init__(self, root, db):
        self.root, self.db = root, db
        self.lock = threading.RLock()

    def staged(self, path):
        return self.root / ("stage-" + digest(os.fsencode(path)) + ".blob")

    def get(self, path):
        with self.lock:
            return self.db.execute(f"SELECT {FIELDS} FROM photos WHERE source=?", (str(path),)).fetchone()

    def preview(self, path):
        with self.lock:
            row = self.db.execute("SELECT preview FROM photos WHERE source=?", (str(path),)).fetchone()
        return io.BytesIO(row[0])

    def face_scores(self, path, fingerprint, detector, detect):
        with self.lock:
            row = self.db.execute("SELECT scores FROM face_results WHERE fingerprint=? AND detector=?",
                                  (fingerprint, detector)).fetchone()
        if row is not None:
            return json.loads(row[0]), True
        scores = detect(self.preview(path).getvalue())
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO face_results VALUES (?,?,?)",
                            (fingerprint, detector, json.dumps(scores)))
        return scores, False

    def index(self, path, prepare):
        stamp = version(path)
        row = self.get(path)
        if row and row["version"] == stamp:
            return row, True
        image, profile, metadata, key, size = prepare(path)
        try:
            candidate = describe(path, image)
            if image.size != size:
                image = image.resize(size, Image.Resampling.LANCZOS)
            data = encode(image, profile, metadata)
            thumbnail = preview_bytes(image)
            suffix = ".png" if image.mode == "RGBA" else ".jpg"
        finally:
            image.close()
        if version(path) != stamp:
            raise IOError("Image changed during analysis. Run again to refresh it.")
        check_space(self.root, len(data) + len(thumbnail))
        self.write_stage(path, data)
        values = (str(path), stamp, key, *candidate.size, candidate.signature,
                  candidate.center_signature, candidate.colors, candidate.sharpness,
                  bool(metadata), suffix, digest(data), None, thumbnail)
        # Each worker commits its own result before returning to the coordinator.
        with self.lock, self.db:
            self.db.execute(f"INSERT OR REPLACE INTO photos ({FIELDS}, preview) "
                            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", values)
        return self.get(path), False

    def write_stage(self, path, data):
        with tempfile.NamedTemporaryFile(dir=self.root, prefix="stage-", suffix=".partial",
                                         delete=False) as stream:
            temp = Path(stream.name)
            try:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
                stream.close()
                temp.replace(self.staged(path))
            finally:
                temp.unlink(missing_ok=True)

    @staticmethod
    def candidate(row):
        return Candidate(Path(row["source"]), (row["width"], row["height"]),
                         row["signature"], row["colors"], row["sharpness"],
                         center_signature=row["center"])

    @staticmethod
    def valid(path, checksum):
        try:
            return not path.is_symlink() and path.is_file() and digest(path.read_bytes()) == checksum
        except OSError:
            return False

    def materialize(self, path, row, prepare):
        """Locate a checked resized copy. Rebuild only if no intact copy survives."""
        staged = self.staged(path)
        if self.valid(staged, row["checksum"]):
            return staged
        if row["previous"] and self.valid(Path(row["previous"]), row["checksum"]):
            return Path(row["previous"])
        if version(path) != row["version"]:
            raise IOError("Source changed since analysis. Run again to refresh it.")
        image, profile, metadata, key, size = prepare(path)
        try:
            if image.size != size:
                image = image.resize(size, Image.Resampling.LANCZOS)
            data = encode(image, profile, metadata)
        finally:
            image.close()
        if key != row["fingerprint"] or digest(data) != row["checksum"]:
            raise IOError("Source no longer matches its checkpoint. Refresh the cache.")
        check_space(self.root, len(data))
        self.write_stage(path, data)
        return staged

    def begin(self, parent, paths, skipped, settings, name):
        # A changed selection or file version must never reuse a partial export.
        signature = hashlib.sha256(json.dumps(settings, sort_keys=True).encode())
        for path in paths:
            row = self.get(path)
            signature.update(json.dumps([str(path), row["version"] if row else None,
                                         str(skipped.get(path, ""))]).encode())
        job = digest(os.fsencode(parent) + signature.digest())
        row = self.db.execute("SELECT folder FROM jobs WHERE id=?", (job,)).fetchone()
        if row:
            folder = Path(row[0])
            if (folder.parent == parent and not folder.is_symlink() and
                    (folder / ".photo-deduplicator-export").is_file()):
                return job, folder, True
        check_space(parent, 0)
        folder = parent / name
        folder.mkdir()
        (folder / ".photo-deduplicator-export").touch()
        with self.db:
            self.db.execute("DELETE FROM saved WHERE job=?", (job,))
            self.db.execute("INSERT OR REPLACE INTO jobs VALUES (?,?)", (job, str(folder)))
        return job, folder, False

    def publish(self, job, folder, path, row, prepare):
        source = Path(row["source"])
        previous = self.db.execute("SELECT filename,checksum FROM saved WHERE job=? AND source=?",
                                   (job, str(path))).fetchone()
        if previous and previous[1] == row["checksum"] and self.valid(folder / previous[0], previous[1]):
            return previous[0]
        cached = self.materialize(source, row, prepare)
        stem = path.stem[:56]
        number = 1
        while True:
            name = stem if number == 1 else f"{stem} ({number})"
            target = folder / (name + row["suffix"])
            if not os.path.lexists(target):
                break
            number += 1
        # Commit the intended name first so an interruption after the move
        # cannot produce a second copy when the job restarts.
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO saved VALUES (?,?,?,?)",
                            (job, str(path), target.name, row["checksum"]))
        with target.open("xb"):
            pass
        try:
            # Only move private staging files. Never move or link an earlier export.
            moved = False
            if cached == self.staged(source):
                try:
                    cached.replace(target)
                    moved = True
                except OSError as error:
                    if error.errno != errno.EXDEV:
                        raise
            if not moved:
                data = cached.read_bytes()
                if digest(data) != row["checksum"]:
                    raise IOError("Resized copy changed during export")
                check_space(folder, len(data))
                with tempfile.NamedTemporaryFile(dir=folder, suffix=".partial", delete=False) as out:
                    temp = Path(out.name)
                    try:
                        out.write(data)
                        out.close()
                        os.replace(temp, target)
                    finally:
                        temp.unlink(missing_ok=True)
        except Exception:
            target.unlink(missing_ok=True)
            raise
        with self.db:
            self.db.execute("UPDATE photos SET previous=? WHERE source=?", (str(target), str(source)))
        return target.name

    def clear(self):
        # Never follow stored source or output paths when clearing the index.
        for item in self.root.glob("stage-*.blob"):
            if re.fullmatch(r"stage-[0-9a-f]{64}\.blob", item.name):
                item.unlink(missing_ok=True)
        with self.db:
            self.db.execute("DELETE FROM face_results")
            self.db.execute("DELETE FROM photos")
            self.db.execute("DELETE FROM saved")
            self.db.execute("DELETE FROM jobs")
        self.db.execute("VACUUM")

    def finish(self, job, files):
        with self.db:
            self.db.execute("DELETE FROM saved WHERE job=?", (job,))
            self.db.execute("DELETE FROM jobs WHERE id=?", (job,))
        for path in files:
            self.staged(path).unlink(missing_ok=True)
