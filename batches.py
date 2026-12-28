"""Persistent, sequential export queue for the desktop app."""
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import subprocess
import sys
from contextlib import contextmanager

from PySide6.QtCore import Qt, QUrl, QSettings
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QLabel, QPushButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QHeaderView)


@dataclass
class Batch:
    sources: list[str]
    output: str = ""
    summary: str = ""

    @property
    def name(self):
        first = Path(self.sources[0])
        extra = len(self.sources) - 1
        return (first.name or str(first)) + (f" + {extra} more" if extra else "")


def load_queue(settings):
    return [Batch(**item) for item in json.loads(settings.value("batchQueue", "[]"))]


def save_queue(settings, batches):
    settings.setValue("batchQueue", json.dumps([asdict(batch) for batch in batches]))
    settings.sync()
    if settings.status() != QSettings.Status.NoError:
        raise OSError("Could not save the queue. Check available disk space.")


@contextmanager
def prevent_idle_sleep(log):
    process = None
    if sys.platform == "darwin":
        try:
            process = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())], stdin=subprocess.DEVNULL)
        except OSError as error:
            log(f"Could not prevent idle sleep — {error}")
    try:
        yield
    finally:
        if process:
            process.terminate()
            process.wait()


class BatchDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("review")
        self.setWindowTitle("Batch queue")
        self.setAcceptDrops(True)
        self.resize(790, 520)
        self.batches = load_queue(parent.settings)
        self.selection = parent.files.copy()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        title = QLabel("Batch queue")
        title.setObjectName("heading")
        layout.addWidget(title)
        hint = QLabel("Drop folders here for one batch per folder. To compare photos across folders, "
                      "select them together in the main window and add the selection as one batch.")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        def row():
            line = QHBoxLayout()
            layout.addLayout(line)
            return line

        def button(line, text, slot, style=""):
            item = QPushButton(text)
            item.setObjectName(style)
            item.setAutoDefault(False)
            item.clicked.connect(slot)
            line.addWidget(item)
            return item

        inputs = row()
        button(inputs, "Add folder…", self.add_folder)
        self.combined = button(inputs, "Add selection as one", lambda: self.enqueue(self.selection))
        self.separate = button(inputs, "Add separately", lambda: self.enqueue(self.selection, True))
        inputs.addStretch()
        self.list = QTreeWidget()
        self.list.setHeaderLabels(["Batch", "Sources", "Status"])
        self.list.setRootIsDecorated(False)
        self.list.setAlternatingRowColors(True)
        self.list.setAcceptDrops(False)
        self.list.setStyleSheet("""
            QTreeWidget {background:white; alternate-background-color:#f7f8ff; border:1px solid #dfe1ee;
                         border-radius:8px; selection-background-color:#e4e0ff; selection-color:#342685}
            QTreeWidget::item {padding:7px}
            QHeaderView::section {background:#eeeff9; color:#424760; border:0; padding:7px}
        """)
        self.list.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.list.setColumnWidth(1, 86)
        self.list.setColumnWidth(2, 235)
        self.list.currentItemChanged.connect(self.update_buttons)
        layout.addWidget(self.list, 1)
        tools = row()
        self.remove = button(tools, "Remove", self.remove_selected)
        self.clear_done = button(tools, "Clear finished", self.clear_finished)
        tools.addStretch()
        self.open = button(tools, "Show output folder", self.open_output)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setTextFormat(Qt.TextFormat.PlainText)
        self.info.setObjectName("hint")
        layout.addWidget(self.info)
        footer = row()
        self.pending = QLabel()
        footer.addWidget(self.pending, 1)
        button(footer, "Close", self.reject)
        self.start = button(footer, "Run queue", self.accept, "main")
        self.refresh()

    def refresh(self):
        self.list.clear()
        for batch in self.batches:
            item = QTreeWidgetItem([batch.name, str(len(batch.sources)), batch.summary or "Waiting"])
            item.setToolTip(0, "\n".join(batch.sources))
            item.setToolTip(2, batch.output or batch.summary)
            self.list.addTopLevelItem(item)
        waiting = sum(not b.output for b in self.batches)
        self.pending.setText(f"{waiting} waiting  ·  {len(self.batches)-waiting} finished")
        self.start.setEnabled(bool(waiting))
        self.clear_done.setEnabled(waiting < len(self.batches))
        self.combined.setEnabled(bool(self.selection))
        self.separate.setEnabled(len(self.selection) > 1)
        self.update_buttons()
        window = self.parent()
        mode = window.mode.currentText()
        if mode != "Exact":
            mode += f" {window.slider.value()}/20 · Automatic recommendations"
        faces = window.face_mode.currentText()
        if window.face_mode.currentData() != "off":
            faces += f" ({window.confidence.value():.2f})"
        self.info.setText(f"{mode}  ·  Face detection: {faces}\n"
                          f"Duplicates are compared within each batch only. Each batch exports separately.\n"
                          f"Destination  ·  {window.destination}")

    def update_buttons(self):
        index = self.list.indexOfTopLevelItem(self.list.currentItem())
        self.remove.setEnabled(index >= 0)
        self.open.setEnabled(index >= 0 and bool(self.batches[index].output))

    def store(self, batches):
        try:
            save_queue(self.parent().settings, batches)
        except OSError as error:
            self.info.setText(str(error))
            self.start.setEnabled(False)
            return
        self.batches = batches
        self.refresh()

    def enqueue(self, paths, separate=False):
        paths = list(dict.fromkeys(str(Path(p).absolute()) for p in paths))
        existing = {p for b in self.batches if not b.output for p in b.sources}
        if not paths or any(p in existing for p in paths):
            self.info.setText("A source is already waiting. Remove that batch first or choose different folders.")
            return
        additions = [Batch([p]) for p in paths] if separate else [Batch(paths)]
        self.store(self.batches + additions)
        self.list.scrollToBottom()

    def add_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Add folder as a batch")
        if path:
            self.enqueue([path])

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.enqueue(paths, True)
            event.acceptProposedAction()

    def remove_selected(self):
        index = self.list.indexOfTopLevelItem(self.list.currentItem())
        if index >= 0:
            self.store(self.batches[:index] + self.batches[index+1:])

    def clear_finished(self):
        self.store([b for b in self.batches if not b.output])

    def open_output(self):
        index = self.list.indexOfTopLevelItem(self.list.currentItem())
        if index >= 0 and self.batches[index].output:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.batches[index].output))
