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
from faces import FaceScan, MODES


class Export(QThread):
    update = Signal(int, int, str, object)
    result = Signal(object, object)
    failed = Signal(str)

    activity = Signal(str)
    grouping = Signal(int, int)
    scanning = Signal(int, int, str)
    review = Signal(object)

    def __init__(self, sources, destination, mode, limit, cache_parent, face_mode="off", confidence=.75):
        super().__init__()
        self.sources, self.destination = sources, destination
        self.mode, self.limit = mode, limit
        self.cache_parent = cache_parent
        self.face_mode, self.confidence = face_mode, confidence
        self.decided = Event()
        self.choices = None

    def run(self):
        try:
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

    def export(self, log, cache):
        faces = FaceScan(self.face_mode, self.confidence) if self.face_mode != "off" else None
        skipped = {}
        log(f"Starting {self.mode} mode" + (f" — sensitivity {self.limit}/20" if self.limit else ""))
        files, errors, groups = analyze(self.sources, self.limit, self.scanning.emit,
                                        self.isInterruptionRequested, log=log,
                                        grouping=self.grouping.emit, cache=cache, faces=faces)
        if groups and not self.isInterruptionRequested():
            log("Waiting for your review before exporting")
            self.review.emit((groups, cache.preview))
            while not self.decided.wait(.1):
                if self.isInterruptionRequested():
                    break
            if self.choices is None or self.isInterruptionRequested():
                log("Review cancelled. Analysis and resized copies are saved for next time.")
                return None, Counter()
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
        self.resize(720, 745)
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
        self.setStyleSheet("""
            QWidget {background:#f5f6f1; color:#1b332f; font-size:15px}
            QLabel#heading {font-size:30px; font-weight:700}
            QLabel#section {font-size:12px; font-weight:700; color:#427069}
            QLabel#drop {border:1px dashed #89aaa0; border-radius:12px;
                         background:#ebf1ea; padding:16px; font-weight:600}
            QPushButton {border:1px solid #c1d1cb; border-radius:9px; background:white;
                         padding:10px 16px; font-weight:600}
            QPushButton:hover {background:#dcebe3}
            QPushButton:disabled {background:#e5e9e4; color:#71877f}
            QPushButton#main:enabled {background:#176354; color:white; border:0; padding:14px}
            QPushButton#main:hover:enabled {background:#104c41}
            QComboBox {background:white; border:1px solid #c1d1cb; border-radius:8px; padding:8px}
            QSlider::groove:horizontal {height:5px; background:#ccdad3; border-radius:2px}
            QSlider::handle:horizontal {background:#176354; width:16px; margin:-6px 0; border-radius:8px}
            QProgressBar {background:#dfe6df; border:0; border-radius:4px; max-height:8px}
            QProgressBar::chunk {background:#388672; border-radius:4px}
        """)
        box = QVBoxLayout(self)
        box.setContentsMargins(32, 28, 32, 28)
        box.setSpacing(8)

        def label(text, style=""):
            item = QLabel(text)
            item.setTextFormat(Qt.TextFormat.PlainText)
            item.setWordWrap(True)
            item.setObjectName(style)
            box.addWidget(item)
            return item

        label("Photo Deduplicator", "heading")
        label("Keep one copy of each photo and resize to about 1 megapixel.\nYour original files stay untouched.")
        box.addSpacing(6)
        self.selection = label("Drop photos or folders here", "drop")
        self.selection.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.selection.setMinimumHeight(78)
        row = QHBoxLayout()
        box.addLayout(row)
        self.choices = []
        for title, slot in [("Add photos", self.add_files), ("Add folder", self.add_folder),
                            ("Clear", self.clear)]:
            button = QPushButton(title)
            button.clicked.connect(slot)
            self.choices.append(button)
            row.addWidget(button)
        box.addSpacing(6)
        label("MATCHING MODE", "section")
        controls = QHBoxLayout()
        box.addLayout(controls)
        self.mode = QComboBox()
        self.mode.addItems(list(PRESETS))
        self.mode.setMinimumWidth(158)
        self.mode.setCurrentText("Balanced")
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(1, 20)
        self.slider.setAccessibleName("Similarity sensitivity")
        self.level = QLabel()
        self.level.setMinimumWidth(60)
        controls.addWidget(self.mode)
        controls.addWidget(QLabel("Sensitivity"))
        controls.addWidget(self.slider, 1)
        controls.addWidget(self.level)
        self.choices.extend([self.mode, self.slider])
        self.help = label("")
        self.mode.currentTextChanged.connect(self.preset)
        self.slider.valueChanged.connect(lambda value: self.level.setText(f"{value} / 20"))
        self.preset("Balanced")
        face_row = QHBoxLayout()
        box.addLayout(face_row)
        face_row.addWidget(QLabel("Face detection"))
        self.face_mode = QComboBox()
        for key, title in MODES.items():
            self.face_mode.addItem(title, key)
        self.face_mode.setToolTip("YuNet checks visible faces locally. Count faces only keeps all photos eligible.")
        self.face_mode.setAccessibleName("Face detection")
        face_row.addWidget(self.face_mode, 1)
        face_row.addWidget(QLabel("Confidence"))
        self.confidence = QDoubleSpinBox()
        self.confidence.setAccessibleName("Minimum face confidence")
        self.confidence.setRange(.50, 1.00)
        self.confidence.setSingleStep(.05)
        self.confidence.setValue(.75)
        self.confidence.setEnabled(False)
        self.face_mode.currentIndexChanged.connect(lambda i: self.confidence.setEnabled(i != 0))
        face_row.addWidget(self.confidence)
        self.choices.extend([self.face_mode, self.confidence])
        label("SAVE A NEW FOLDER IN", "section")
        row = QHBoxLayout()
        box.addLayout(row)
        self.location = QLabel(str(self.destination))
        self.location.setTextFormat(Qt.TextFormat.PlainText)
        self.location.setWordWrap(True)
        row.addWidget(self.location, 1)
        change = QPushButton("Change…")
        change.clicked.connect(self.change)
        self.choices.append(change)
        row.addWidget(change)
        cache_row = QHBoxLayout()
        box.addLayout(cache_row)
        self.cache_label = QLabel()
        self.cache_label.setTextFormat(Qt.TextFormat.PlainText)
        self.cache_label.setStyleSheet("font-size:13px; color:#427069")
        cache_row.addWidget(self.cache_label, 1)
        choose_cache = QPushButton("Cache location…")
        choose_cache.clicked.connect(self.change_cache)
        self.choices.append(choose_cache)
        cache_row.addWidget(choose_cache)
        clear_cache = QPushButton("Clear cache")
        clear_cache.clicked.connect(self.clear_cache)
        self.choices.append(clear_cache)
        cache_row.addWidget(clear_cache)
        self.refresh_cache()
        box.addStretch()
        self.status = label("JPEG, HEIC, PNG, WebP, TIFF, BMP and AVIF")
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setValue(0)
        box.addWidget(self.progress)
        self.log_box = QWidget()
        log_layout = QVBoxLayout(self.log_box)
        log_layout.setContentsMargins(0, 0, 0, 0)
        self.log_title = QLabel("ACTIVITY LOG")
        self.log_title.setObjectName("section")
        heading = QHBoxLayout()
        heading.addWidget(self.log_title)
        heading.addStretch()
        self.cpu_label = QLabel()
        self.cpu_label.setStyleSheet("font-size:13px; color:#427069")
        self.cpu_label.setToolTip("CPU time used by the whole app over the last half second. "
                                  "One core equals one fully busy logical CPU.")
        heading.addWidget(self.cpu_label)
        log_layout.addLayout(heading)
        self.cpu_timer = QTimer(self)
        self.cpu_timer.setInterval(500)
        self.cpu_timer.timeout.connect(self.refresh_cpu)
        self.activity = QPlainTextEdit()
        self.activity.setReadOnly(True)
        self.activity.setAccessibleName("Activity log")
        self.activity.setMaximumBlockCount(500)
        self.activity.setMinimumHeight(88)
        self.activity.setMaximumHeight(165)
        self.activity.setStyleSheet("background:white; border:1px solid #c1d1cb;"
                                    "border-radius:8px; padding:5px; font-size:13px")
        log_layout.addWidget(self.activity)
        self.log_box.hide()
        box.addWidget(self.log_box, 1)
        self.open_folder = QPushButton("Show output folder")
        self.open_folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.output))))
        self.open_folder.hide()
        box.addWidget(self.open_folder)
        self.action = QPushButton("Deduplicate and resize")
        self.action.setObjectName("main")
        self.action.setEnabled(False)
        self.action.clicked.connect(self.start_or_stop)
        box.addWidget(self.action)

    def preset(self, mode):
        self.slider.setEnabled(mode != "Exact")
        if mode == "Exact":
            self.level.setText("Off")
            self.help.setText("Only identical pixels are grouped. No review needed.")
        else:
            self.slider.setValue(PRESETS[mode])
            self.level.setText(f"{self.slider.value()} / 20")
            self.help.setText("Higher sensitivity finds more potential matches for side-by-side review.")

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
        self.action.setEnabled(bool(n))
        self.open_folder.hide()
        self.progress.setValue(0)
        self.status.setText("Includes subfolders. Smaller photos keep their dimensions.")

    def clear(self):
        self.log_box.hide()
        self.files.clear()
        self.add([])

    def dragEnterEvent(self, event):
        if self.job is None and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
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
            self.location.setText(path)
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

    def start_or_stop(self):
        if self.job is not None:
            self.job.requestInterruption()
            self.action.setEnabled(False)
            self.status.setText("Stopping after active tasks finish…")
            return
        self.open_folder.hide()
        for button in self.choices:
            button.setEnabled(False)
        self.action.setText("Stop")
        self.progress.setRange(0, 0)
        self.status.setText("Looking for photos…")
        mode = self.mode.currentText()
        self.job = Export(self.files.copy(), self.destination, mode,
                          0 if mode == "Exact" else self.slider.value(), self.cache_parent,
                          self.face_mode.currentData(), self.confidence.value())
        self.activity.clear()
        self.available = cpu_count()
        self.cpu_meter = CpuMeter()
        self.cpu_label.setText(f"{self.available} logical CPUs available")
        self.cpu_timer.start()
        self.log_box.show()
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
        self.action.setEnabled(True)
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
