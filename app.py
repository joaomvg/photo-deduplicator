"""Desktop interface for Photo Deduplicator."""
import sys
from pathlib import Path
from PySide6.QtCore import QThread, Signal, QUrl, QStandardPaths, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QFileDialog, QHBoxLayout, QLabel,
                               QPushButton, QProgressBar, QVBoxLayout, QWidget)
from photos import run, EXTENSIONS


class Export(QThread):
    update = Signal(int, int, str, object)
    result = Signal(object, object)
    failed = Signal(str)

    def __init__(self, sources, destination):
        super().__init__()
        self.sources, self.destination = sources, destination

    def run(self):
        try:
            self.result.emit(*run(self.sources, self.destination, self.update.emit,
                                  self.isInterruptionRequested))
        except Exception as error:
            self.failed.emit(str(error))


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Photo Deduplicator")
        self.setAcceptDrops(True)
        self.resize(660, 530)
        self.setMinimumWidth(540)
        self.files = []
        self.destination = Path(QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.PicturesLocation) or Path.home())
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
            QProgressBar {background:#dfe6df; border:0; border-radius:4px; max-height:8px}
            QProgressBar::chunk {background:#388672; border-radius:4px}
        """)
        box = QVBoxLayout(self)
        box.setContentsMargins(32, 28, 32, 28)
        box.setSpacing(12)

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
        box.addStretch()
        self.status = label("JPEG, HEIC, PNG, WebP, TIFF, BMP and AVIF")
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setValue(0)
        box.addWidget(self.progress)
        self.open_folder = QPushButton("Show output folder")
        self.open_folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.output))))
        self.open_folder.hide()
        box.addWidget(self.open_folder)
        self.action = QPushButton("Deduplicate and resize")
        self.action.setObjectName("main")
        self.action.setEnabled(False)
        self.action.clicked.connect(self.start_or_stop)
        box.addWidget(self.action)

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
            self.location.setText(path)
            self.open_folder.hide()

    def start_or_stop(self):
        if self.job is not None:
            self.job.requestInterruption()
            self.action.setEnabled(False)
            self.status.setText("Stopping after the current photo…")
            return
        self.open_folder.hide()
        for button in self.choices:
            button.setEnabled(False)
        self.action.setText("Stop")
        self.progress.setRange(0, 0)
        self.status.setText("Looking for photos…")
        self.job = Export(self.files.copy(), self.destination)
        self.job.update.connect(self.update_progress)
        self.job.result.connect(self.complete)
        self.job.failed.connect(self.failure)
        self.job.finished.connect(self.finished)
        self.job.start()

    def update_progress(self, i, total, name, counts):
        self.progress.setRange(0, total)
        self.progress.setValue(i)
        self.status.setText(f"{i+1} of {total}  ·  {name[:45]}\n"
                            f"{counts['exported']} saved  ·  {counts['duplicate']} duplicates")

    def complete(self, folder, counts):
        stopped = folder is None or counts["remaining"]
        self.progress.setRange(0, 100)
        total = counts["exported"] + counts["duplicate"] + counts["error"] + counts["remaining"]
        self.progress.setValue(round(100 * (total - counts["remaining"]) / max(1, total)))
        self.output = folder
        self.open_folder.setVisible(folder is not None)
        self.status.setText(("Stopped" if stopped else "Complete") +
                            f"  ·  {counts['exported']} saved  ·  {counts['duplicate']} duplicates"
                            f"  ·  {counts['error']} errors" +
                            ("\nSee report.json for details." if counts["error"] else ""))

    def failure(self, message):
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.status.setText(message)

    def finished(self):
        self.job.deleteLater()
        self.job = None
        for button in self.choices:
            button.setEnabled(True)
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
