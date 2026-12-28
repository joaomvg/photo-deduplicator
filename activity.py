"""One timestamped activity log per run, including work before a folder exists."""
from contextlib import contextmanager
from datetime import datetime
import os
import shutil
import time
import tempfile


def cpu_count():
    return (getattr(os, "process_cpu_count", os.cpu_count)() or 1)


class CpuMeter:
    """Process CPU seconds per elapsed second, across all application threads."""
    def __init__(self):
        self.wall = time.perf_counter()
        self.cpu = time.process_time()

    def sample(self):
        wall, cpu = time.perf_counter(), time.process_time()
        elapsed = wall - self.wall
        used = (cpu - self.cpu) / elapsed if elapsed > 0 else 0.0
        self.wall, self.cpu = wall, cpu
        return used


@contextmanager
def activity_log(display):
    # Spill large logs to a temporary file. Cancelling review leaves no export.
    with tempfile.SpooledTemporaryFile(max_size=512 * 1024, mode="w+t", encoding="utf-8") as history:
        def log(message):
            text = str(message).replace("\n", " ").replace("\r", " ")
            line = f"{datetime.now():%H:%M:%S}  {text}"
            display(line)
            history.write(line + "\n")

        def save(folder):
            history.seek(0)
            try:
                path = folder / "activity.log"
                if path.exists():
                    path = folder / f"activity-resume-{datetime.now():%Y%m%d-%H%M%S-%f}.log"
                with path.open("x", encoding="utf-8") as out:
                    shutil.copyfileobj(history, out)
            except OSError as error:
                display(f"Could not save activity.log — {error}")

        try:
            yield log, save
        except Exception as error:
            log(f"Failed — {error}")
            raise
