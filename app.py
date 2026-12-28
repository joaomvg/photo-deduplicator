"""Desktop interface for Photo Deduplicator."""
import sys
import shutil
from threading import Event
from collections import Counter
from pathlib import Path
from PySide6.QtCore import QThread, QTimer, QSettings, Signal, QUrl, QStandardPaths, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QFileDialog, QHBoxLayout, QLabel,
                               QPushButton, QProgressBar, QVBoxLayout, QWidget)
from PySide6.QtWidgets import QDoubleSpinBox, QMessageBox, QComboBox, QSlider, QDialog, QPlainTextEdit
from activity import activity_log, CpuMeter, cpu_count
from photo_cache import DEFAULT_PARENT, CACHE_DIR, open_cache
from photos import run, analyze, EXTENSIONS
from similarity import PRESETS, exclusions
from review import Review
from theme import STYLE, graphic, illustration, flag
from PySide6.QtGui import QIcon
from faces import FaceScan, MODES
from batches import BatchDialog, load_queue, save_queue, prevent_idle_sleep


class Export(QThread):
    update = Signal(int, int, str, object)
    result = Signal(object, object)
    failed = Signal(str)

    activity = Signal(str)
    grouping = Signal(int, int)
    scanning = Signal(int, int, str)
    review = Signal(object)
    batch_started = Signal(int, int, str)
    queue_done = Signal(str, object, bool)

    def __init__(self, sources, destination, mode, limit, cache_parent, face_mode="off", confidence=.75, queue_store=None):
        super().__init__()
        self.sources, self.destination = sources, destination
        self.mode, self.limit = mode, limit
        self.cache_parent = cache_parent
        self.face_mode, self.confidence = face_mode, confidence
        self.queue_store = queue_store
        self.decided = Event()
        self.choices = None

    def run(self):
        try:
            if self.queue_store:
                with prevent_idle_sleep(self.activity.emit):
                    self.run_queue()
                return
            with activity_log(self.activity.emit) as (log, save):
                if self.cache_parent == DEFAULT_PARENT:
                    DEFAULT_PARENT.mkdir(parents=True, exist_ok=True)
                with open_cache(self.cache_parent) as cache:
                    folder, counts = self.export(log, cache)
                if folder is not None:
                    save(folder)
                self.result.emit(folder, counts)
        except Exception as error:
            self.failed.emit(str(error))

    def run_queue(self):
        settings = QSettings(*self.queue_store)
        settings.sync()
        batches = load_queue(settings)
        pending = [b for b in batches if not b.output]
        if self.cache_parent == DEFAULT_PARENT:
            DEFAULT_PARENT.mkdir(parents=True, exist_ok=True)
        totals = Counter()
        completed = 0
        with open_cache(self.cache_parent) as cache:
            for index, batch in enumerate(pending, 1):
                if self.isInterruptionRequested():
                    break
                self.sources = list(map(Path, batch.sources))
                self.batch_started.emit(index, len(pending), batch.name)
                with activity_log(self.activity.emit) as (log, save):
                    log(f"Batch {index} of {len(pending)} — {batch.name}")
                    missing = next((p for p in self.sources if not p.exists()), None)
                    if missing:
                        batch.summary = "Source missing · retry"
                        log(f"Waiting for missing source — {missing}")
                    else:
                        folder, counts = self.export(log, cache)
                        if folder is not None:
                            save(folder)
                        if counts["empty"]:
                            batch.summary = "No photos · retry"
                            save_queue(settings, batches)
                            continue
                        if folder is None or counts["remaining"]:
                            break
                        batch.output = str(folder)
                        batch.summary = f"{counts['exported']} saved · {counts['error']} errors"
                        totals.update(counts)
                        completed += 1
                    save_queue(settings, batches)
        waiting = len(pending) - completed
        state = "Queue stopped" if self.isInterruptionRequested() else "Queue finished"
        summary = (f"{state}  ·  {completed} batches completed  ·  {totals['exported']} saved"
                   f"  ·  {totals['error']} errors  ·  {waiting} waiting")
        self.activity.emit(summary)
        self.queue_done.emit(summary, self.destination if completed else None, not waiting)

    def export(self, log, cache):
        faces = FaceScan(self.face_mode, self.confidence) if self.face_mode != "off" else None
        skipped = {}
        log(f"Starting {self.mode} mode" + (f" — sensitivity {self.limit}/20" if self.limit else ""))
        files, errors, groups = analyze(self.sources, self.limit, self.scanning.emit,
                                        self.isInterruptionRequested, log=log,
                                        grouping=self.grouping.emit, cache=cache, faces=faces)
        if self.isInterruptionRequested():
            return None, Counter()
        if self.queue_store and not files and not errors:
            log("No supported photos found. Skipping empty batch.")
            return None, Counter(empty=1)
        if groups and self.queue_store:
            self.choices = [{group[0].path} for group in groups]
            log(f"Using recommendations for {len(groups)} groups")
        elif groups:
            log("Waiting for your review before exporting")
            self.review.emit((groups, cache.preview))
            while not self.decided.wait(.1):
                if self.isInterruptionRequested():
                    break
            if self.choices is None or self.isInterruptionRequested():
                log("Review cancelled. Analysis and resized copies are saved for next time.")
                return None, Counter()
        if groups and not self.isInterruptionRequested():
            skipped = exclusions(groups, self.choices)
            for number, selected in enumerate(self.choices, 1):
                names = ", ".join(path.name for path in sorted(selected))
                log(f"Group {number} — selected {names}")
        return run(self.sources, self.destination, self.update.emit,
                   self.isInterruptionRequested, scan=(files, errors), skipped=skipped, log=log,
                   settings=dict(mode=self.mode, threshold=self.limit), cache=cache, faces=faces)


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Photo Deduplicator")
        self.setAcceptDrops(True)
        self.resize(940, 674)
        self.settings = QSettings("Photo Deduplicator", "Photo Deduplicator")
        self.cache_parent = Path(self.settings.value("cacheParent", str(DEFAULT_PARENT)))
        self.setMinimumWidth(540)
        self.files = []
        self.destination = Path(QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.PicturesLocation) or Path.home())
        last = self.settings.value("lastDestination", "")
        if last and Path(last).is_dir():
            self.destination = Path(last)
        self.job = None
        self.setObjectName("window")
        self.setStyleSheet(STYLE)
        self.setWindowIcon(QIcon(graphic("logo", 48, "white")))
        box = QVBoxLayout(self)
        box.setContentsMargins(26, 22, 26, 22)
        box.setSpacing(18)
        self.choices = []

        def row(parent, spacing=10):
            layout = QHBoxLayout()
            layout.setSpacing(spacing)
            parent.addLayout(layout)
            return layout

        def label(parent, text, style="", wrap=False, stretch=0):
            item = QLabel(text)
            item.setTextFormat(Qt.TextFormat.PlainText)
            item.setWordWrap(wrap)
            item.setObjectName(style)
            parent.addWidget(item, stretch)
            return item

        def panel(parent, name="panel", stretch=0):
            widget = QWidget()
            widget.setObjectName(name)
            parent.addWidget(widget, stretch)
            layout = QVBoxLayout(widget)
            layout.setContentsMargins(20, 17, 20, 17)
            layout.setSpacing(11)
            return layout

        def button(parent, title, slot, style="", icon=None):
            item = QPushButton(title)
            item.setObjectName(style)
            if icon:
                item.setIcon(QIcon(graphic(icon, 18, "white" if style == "add" else "#5749c0")))
            item.setCursor(Qt.CursorShape.PointingHandCursor)
            item.clicked.connect(slot)
            self.choices.append(item)
            parent.addWidget(item)
            return item

        header = row(box, 13)
        header.addWidget(illustration("logo", 44, "white"))
        title = QVBoxLayout()
        title.setSpacing(2)
        header.addLayout(title, 1)
        label(title, "Photo Deduplicator", "heading")
        label(title, "Remove duplicates and export resized copies at about 1 MP.", "hint", True)
        self.queue_button = button(header, "Batch queue", self.manage_queue)
        self.refresh_queue()
        label(header, "●   Runs locally", "badge")

        body = row(box, 18)
        box.setStretchFactor(body, 1)
        left = panel(body, "source", 9)
        self.source = left.parentWidget()
        self.intro = QWidget()
        intro = QVBoxLayout(self.intro)
        intro.setContentsMargins(0, 0, 0, 0)
        intro.setSpacing(10)
        intro.addStretch()
        intro.addWidget(illustration("art", 222))
        self.selection = label(intro, "Drop photos or folders here", "drop", True)
        self.selection.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.selection.setMaximumHeight(58)
        self.formats = label(intro, "JPEG, HEIC, PNG, WebP, TIFF, BMP and AVIF", "hint", True)
        self.formats.setAlignment(Qt.AlignmentFlag.AlignCenter)
        left.addWidget(self.intro, 1)

        self.log_box = QWidget()
        log_layout = QVBoxLayout(self.log_box)
        log_layout.setContentsMargins(0, 0, 0, 0)
        heading = row(log_layout)
        self.log_title = label(heading, "Activity", "title", stretch=1)
        self.cpu_label = label(heading, "", "cpu")
        self.cpu_label.setToolTip("CPU time used over the last half second. One core equals one fully busy logical CPU.")
        self.cpu_timer = QTimer(self)
        self.cpu_timer.setInterval(500)
        self.cpu_timer.timeout.connect(self.refresh_cpu)
        self.activity = QPlainTextEdit()
        self.activity.setReadOnly(True)
        self.activity.setAccessibleName("Activity log")
        self.activity.setMaximumBlockCount(500)
        log_layout.addWidget(self.activity)
        self.log_box.hide()
        left.addWidget(self.log_box, 1)
        inputs = row(left)
        inputs.addStretch()
        button(inputs, "Add photos", self.add_files, "add", "photos")
        button(inputs, "Add folder", self.add_folder, "", "folder")
        inputs.addStretch()
        links = row(left)
        links.addStretch()
        self.toggle = button(links, "Show selection", self.toggle_log, "link")
        self.toggle.hide()
        self.choices.remove(self.toggle)
        self.reset = button(links, "Clear selection", self.clear, "link")
        links.addStretch()
        self.reset.hide()
        self.spacer = QWidget()
        self.spacer.setFixedHeight(85)
        left.addWidget(self.spacer)

        right = QVBoxLayout()
        right.setSpacing(14)
        body.addLayout(right, 11)
        options = panel(right, stretch=1)
        heading = row(options)
        heading.addWidget(illustration("settings", 20))
        label(heading, "Analysis settings", "title", stretch=1)
        controls = row(options)
        label(controls, "Matching mode", stretch=1)
        self.mode = QComboBox()
        self.mode.setAccessibleName("Matching mode")
        self.mode.addItems(list(PRESETS))
        self.mode.setCurrentText("Balanced")
        self.mode.setMinimumWidth(186)
        controls.addWidget(self.mode)
        sensitivity = row(options)
        label(sensitivity, "Sensitivity")
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(1, 20)
        self.slider.setAccessibleName("Similarity sensitivity")
        sensitivity.addWidget(self.slider, 1)
        self.level = label(sensitivity, "", "value")
        self.level.setFixedHeight(26)
        self.help = label(options, "", "hint", True)
        self.choices.extend([self.mode, self.slider])
        self.mode.currentTextChanged.connect(self.preset)
        self.slider.valueChanged.connect(lambda value: self.level.setText(f"{value} / 20"))
        self.preset("Balanced")
        line = QWidget()
        line.setObjectName("line")
        line.setFixedHeight(1)
        options.addWidget(line)
        face_row = row(options)
        label(face_row, "Face detection", stretch=1)
        self.face_mode = QComboBox()
        self.face_mode.setMinimumWidth(186)
        for key, text in MODES.items():
            self.face_mode.addItem(text, key)
        self.face_mode.setToolTip("YuNet checks visible faces locally. Count faces only keeps all photos eligible.")
        self.face_mode.setAccessibleName("Face detection")
        face_row.addWidget(self.face_mode)
        confidence = row(options)
        label(confidence, "Minimum confidence", stretch=1)
        self.confidence = QDoubleSpinBox()
        self.confidence.setAccessibleName("Minimum face confidence")
        self.confidence.setToolTip("Higher scores reduce false positives but may miss more faces.")
        self.confidence.setRange(.50, 1.00)
        self.confidence.setSingleStep(.05)
        self.confidence.setValue(.75)
        self.confidence.setEnabled(False)
        self.face_mode.currentIndexChanged.connect(lambda i: self.confidence.setEnabled(i != 0))
        confidence.addWidget(self.confidence)
        self.choices.extend([self.face_mode, self.confidence])

        storage = panel(right)
        heading = row(storage)
        heading.addWidget(illustration("folder", 20))
        label(heading, "Output folder", "title", stretch=1)
        button(heading, "Change…", self.change, "link")
        self.location = label(storage, "", "hint", True)
        self.location.setMaximumHeight(38)
        self.show_location()
        self.cache_label = label(storage, "", "hint", True)
        cache = row(storage)
        button(cache, "Cache location…", self.change_cache, "link")
        button(cache, "Clear cache", self.clear_cache, "link")
        cache.addStretch()
        self.refresh_cache()

        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setValue(0)
        box.addWidget(self.progress)
        footer = row(box)
        footer.addWidget(illustration("shield", 20))
        self.status = label(footer, "Your original files stay untouched.", "hint", True, 1)
        self.open_folder = QPushButton("Show output folder")
        self.open_folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.output))))
        self.open_folder.hide()
        footer.addWidget(self.open_folder)
        self.action = QPushButton("Deduplicate and resize")
        self.action.setObjectName("main")
        self.action.setCursor(Qt.CursorShape.PointingHandCursor)
        self.action.setEnabled(False)
        self.action.clicked.connect(self.start_or_stop)
        footer.addWidget(self.action)

    def toggle_log(self):
        show = self.log_box.isHidden()
        if show:
            self.intro.hide()
            self.spacer.hide()
            self.log_box.show()
        else:
            self.log_box.hide()
            self.intro.show()
            self.spacer.show()
        self.toggle.setText("Show selection" if show else "Show activity")

    def show_location(self):
        path = str(self.destination)
        self.location.setToolTip(path)
        self.location.setText(self.location.fontMetrics().elidedText(path, Qt.TextElideMode.ElideMiddle, 320))

    def preset(self, mode):
        self.slider.setEnabled(mode != "Exact")
        if mode == "Exact":
            self.level.setText("Off")
            self.help.setText("Only identical pixels are grouped. No review needed.")
        else:
            self.slider.setValue(PRESETS[mode])
            self.level.setText(f"{self.slider.value()} / 20")
            self.help.setText("Higher sensitivity finds more matches to review.")

    def refresh_cpu(self):
        self.cpu_label.setText(f"CPU use  ·  {self.cpu_meter.sample():.1f} of {self.available} cores")

    def grouping(self, done, total):
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(done)
        self.status.setText(f"Grouping similar photos  ·  {done} of {total} checked")

    def scanning(self, i, total, name):
        self.progress.setRange(0, total)
        self.progress.setValue(i + 1)
        self.status.setText(f"Analyzing photos  ·  {min(i+1, total)} of {total}  ·  {name[:42]}")

    def review(self, request):
        groups, preview = request
        job = self.job
        if not job or job.isInterruptionRequested():
            return
        self.status.setText(f"Reviewing similar photos  ·  Groups: {len(groups)}")
        try:
            dialog = Review(groups, self, preview)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                job.choices = dialog.choices
            dialog.deleteLater()
        finally:
            job.decided.set()

    def add(self, paths):
        self.files = list(dict.fromkeys(self.files + [Path(p) for p in paths]))
        n = len(self.files)
        self.selection.setText(self.files[0].name if n == 1 else
                               f"{n} items selected" if n else "Drop photos or folders here")
        self.selection.setToolTip("\n".join(map(str, self.files[:20])))
        self.log_box.hide()
        self.intro.show()
        self.spacer.show()
        self.toggle.hide()
        self.reset.setVisible(bool(n))
        self.formats.setText("Subfolders included" if n else "JPEG, HEIC, PNG, WebP, TIFF, BMP and AVIF")
        self.action.setEnabled(bool(n))
        self.open_folder.hide()
        self.progress.setValue(0)
        self.status.setText("Smaller photos keep their dimensions." if n else "Your original files stay untouched.")

    def clear(self):
        self.log_box.hide()
        self.files.clear()
        self.add([])

    def dragEnterEvent(self, event):
        if self.job is None and event.mimeData().hasUrls():
            flag(self.source, "active", True)
            event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        flag(self.source, "active", False)
        event.accept()

    def dropEvent(self, event):
        flag(self.source, "active", False)
        if self.job is None:
            self.add([u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()])
            event.acceptProposedAction()

    def add_files(self):
        patterns = " ".join("*" + ext for ext in sorted(EXTENSIONS))
        paths, _ = QFileDialog.getOpenFileNames(self, "Choose photos", "", f"Photos ({patterns})")
        if paths:
            self.add(paths)

    def add_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Choose photo folder")
        if path:
            self.add([path])

    def change(self):
        path = QFileDialog.getExistingDirectory(self, "Choose destination", str(self.destination))
        if path:
            self.destination = Path(path)
            self.settings.setValue("lastDestination", str(self.destination))
            self.show_location()
            self.open_folder.hide()

    def refresh_cache(self):
        path = self.cache_parent
        try:
            space = shutil.disk_usage(Path.home() if path == DEFAULT_PARENT else path).free
            available = f"{space / 1e9:.1f} GB free"
        except OSError:
            available = "Unavailable"
        name = "System default" if path == DEFAULT_PARENT else path.name or str(path)
        self.cache_label.setText(f"Cache  ·  {name[:32]}  ·  {available}")
        self.cache_label.setToolTip(str(path))

    def clear_cache(self):
        root = self.cache_parent / CACHE_DIR
        if not root.exists():
            self.status.setText("No cache found at this location.")
            return
        answer = QMessageBox.question(self, "Clear cache?",
            f"Remove all checkpoints, previews and temporary copies in {root}?\n"
            "This discards resume progress. Originals and exported photos stay untouched.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            try:
                with open_cache(self.cache_parent) as cache:
                    cache.clear()
                self.status.setText("Cache cleared.")
                self.refresh_cache()
            except Exception as error:
                self.failure(str(error))

    def change_cache(self):
        path = QFileDialog.getExistingDirectory(self, "Choose cache location", str(self.cache_parent))
        if path:
            self.cache_parent = Path(path)
            self.settings.setValue("cacheParent", path)
            self.refresh_cache()

    def queue_settings(self):
        if self.settings.organizationName():
            return self.settings.organizationName(), self.settings.applicationName()
        return self.settings.fileName(), self.settings.format()

    def refresh_queue(self):
        self.settings.sync()
        count = sum(not b.output for b in load_queue(self.settings))
        self.queue_button.setText(f"Batch queue ({count})" if count else "Batch queue")

    def manage_queue(self):
        dialog = BatchDialog(self)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        self.refresh_queue()
        dialog.deleteLater()
        if accepted:
            self.start_or_stop(queued=True)

    def batch_started(self, index, total, name):
        self.log_title.setText(f"Batch {index} of {total}")
        self.log_title.setToolTip(name)
        self.progress.setRange(0, 0)
        self.status.setText(f"Looking for photos in {name[:48]}…")

    def queue_done(self, message, folder, finished):
        self.progress.setRange(0, 100)
        self.progress.setValue(100 if finished else 0)
        self.status.setText(message)
        self.output = folder
        self.open_folder.setVisible(folder is not None)

    def start_or_stop(self, *, queued=False):
        if self.job is not None:
            self.job.requestInterruption()
            self.action.setEnabled(False)
            self.status.setText("Stopping after active tasks finish…")
            return
        self.open_folder.hide()
        for button in self.choices:
            button.setEnabled(False)
        self.action.setEnabled(True)
        self.action.setText("Stop queue" if queued else "Stop")
        self.log_title.setText("Activity")
        self.log_title.setToolTip("")
        self.progress.setRange(0, 0)
        self.status.setText("Looking for photos…")
        mode = self.mode.currentText()
        self.job = Export(self.files.copy(), self.destination, mode,
                          0 if mode == "Exact" else self.slider.value(), self.cache_parent,
                          self.face_mode.currentData(), self.confidence.value(),
                          self.queue_settings() if queued else None)
        self.job.batch_started.connect(self.batch_started)
        self.job.queue_done.connect(self.queue_done)
        self.activity.clear()
        self.available = cpu_count()
        self.cpu_meter = CpuMeter()
        self.cpu_label.setText(f"{self.available} logical CPUs available")
        self.cpu_timer.start()
        self.toggle.show()
        if self.log_box.isHidden():
            self.toggle_log()
        self.job.activity.connect(self.activity.appendPlainText)
        self.job.grouping.connect(self.grouping)
        self.job.scanning.connect(self.scanning)
        self.job.review.connect(self.review)
        self.job.update.connect(self.update_progress)
        self.job.result.connect(self.complete)
        self.job.failed.connect(self.failure)
        self.job.finished.connect(self.finished)
        self.job.start()

    def update_progress(self, i, total, name, counts):
        self.progress.setRange(0, total)
        self.progress.setValue(i)
        self.status.setText(f"Exporting  ·  {i+1} of {total}  ·  {name[:45]}\n"
                            f"{counts['exported']} saved  ·  Duplicates: {counts['duplicate']}")

    def complete(self, folder, counts):
        stopped = folder is None or counts["remaining"]
        self.progress.setRange(0, 100)
        total = sum(counts.values())
        self.progress.setValue(round(100 * (total - counts["remaining"]) / max(1, total)))
        self.output = folder
        self.open_folder.setVisible(folder is not None)
        if folder is None:
            self.status.setText("Cancelled. No photos exported. Reopen the same selection to reuse analysis.")
            return
        self.status.setText(("Stopped" if stopped else "Complete") +
                            f"  ·  {counts['exported']} saved  ·  Duplicates: {counts['duplicate']}"
                            f"  ·  Skipped after review: {counts['similar']}  ·  Errors: {counts['error']}" +
                            (f"  ·  Filtered: {counts['filtered']}" if counts["filtered"] else "") +
                            ("\nSee report.json for details." if counts["error"] else ""))

    def failure(self, message):
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.status.setText(message)

    def finished(self):
        self.refresh_cache()
        self.cpu_timer.stop()
        self.cpu_label.setText(f"{self.available} logical CPUs available")
        self.job.deleteLater()
        self.job = None
        for button in self.choices:
            button.setEnabled(True)
        self.confidence.setEnabled(self.face_mode.currentData() != "off")
        self.slider.setEnabled(self.mode.currentText() != "Exact")
        self.refresh_queue()
        self.action.setEnabled(bool(self.files))
        self.action.setText("Deduplicate and resize")

    def closeEvent(self, event):
        if self.job is not None:
            self.start_or_stop()
            event.ignore()
        else:
            event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = Window()
    window.show()
    sys.exit(app.exec())
