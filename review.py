"""Review similar images before the export begins."""
from theme import flag
from PIL import Image, ImageOps, ImageQt
from PySide6.QtCore import Qt, QRunnable, QThreadPool, QObject, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QDialog, QGridLayout, QHBoxLayout, QLabel,
                               QPushButton, QScrollArea, QVBoxLayout, QWidget)


class PreviewSignals(QObject):
    ready = Signal(int, object, object)


class Preview(QRunnable):
    def __init__(self, signals, page, path, preview):
        super().__init__()
        self.signals, self.page, self.path = signals, page, path
        self.preview = preview

    def run(self):
        try:
            with Image.open(self.preview(self.path) if self.preview else self.path) as source:
                source.draft("RGB", (850, 580))
                thumb = ImageOps.exif_transpose(source)
                thumb.thumbnail((820, 500))
                result = ImageQt.ImageQt(thumb.convert("RGBA")).copy()
        except Exception:
            result = None
        self.signals.ready.emit(self.page, self.path, result)


class Review(QDialog):
    def __init__(self, groups, parent, preview=None):
        super().__init__(parent)
        self.setObjectName("review")
        self.groups = groups
        self.preview = preview
        self.choices = [{group[0].path} for group in groups]
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.signals = PreviewSignals()
        self.signals.ready.connect(self.display)
        self.setWindowTitle("Review similar photos")
        self.resize(900, 590)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        self.title = QLabel()
        self.title.setObjectName("heading")
        header = QHBoxLayout()
        layout.addLayout(header)
        header.addWidget(self.title, 1)
        self.recommended = QPushButton("Export with recommendations")
        self.recommended.setObjectName("add")
        self.recommended.setAutoDefault(False)
        self.recommended.setToolTip("Start export now. Keep your choices and use the recommended photo for every other group.")
        self.recommended.clicked.connect(self.export_recommended)
        header.addWidget(self.recommended)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setObjectName("hint")
        layout.addWidget(self.hint)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        layout.addWidget(self.scroll, 1)
        footer = QHBoxLayout()
        layout.addLayout(footer)
        self.cancel = QPushButton("Cancel export")
        self.cancel.clicked.connect(self.reject)
        self.all = QPushButton("Keep all in group")
        self.all.clicked.connect(self.keep_all)
        self.back = QPushButton("Back")
        self.back.clicked.connect(lambda: self.load(self.page - 1))
        self.forward = QPushButton()
        self.forward.setObjectName("main")
        self.forward.clicked.connect(self.proceed)
        self.count = QLabel()
        for item in (self.cancel, self.all, self.count, self.back, self.forward):
            footer.addWidget(item, 1 if item is self.count else 0)
            if isinstance(item, QPushButton):
                item.setAutoDefault(False)
        self.load(0)

    def load(self, page):
        self.pool.clear()
        self.page = page
        self.items = {}
        self.loading = len(self.groups[page])
        group = self.groups[page]
        self.title.setText(f"Similar photos   ·   Group {page+1} of {len(self.groups)}")
        more = page + 1 < len(self.groups)
        self.recommended.setVisible(more)
        self.hint.setText("Export now to keep your selections and use one recommended photo per remaining group."
                          if more else "Select each version to keep. Recommendations use resolution and sharpness.")
        self.back.setEnabled(page > 0)
        self.forward.setText("Export selection" if page == len(self.groups)-1 else "Next group")
        content = QWidget()
        content.setObjectName("grid")
        grid = QGridLayout(content)
        grid.setSpacing(14)
        grid.setContentsMargins(0, 0, 0, 0)
        for i, photo in enumerate(group):
            card = QWidget()
            card.setObjectName("card")

            grid.addWidget(card, i // 2, i % 2)
            stack = QVBoxLayout(card)
            stack.setContentsMargins(14, 14, 14, 14)
            stack.setSpacing(9)
            canvas = QLabel("Loading…")
            canvas.setStyleSheet("background:#22243d; color:white; border-radius:7px")
            canvas.setAlignment(Qt.AlignmentFlag.AlignCenter)
            canvas.setMinimumWidth(280)
            canvas.setFixedHeight(245)
            stack.addWidget(canvas)
            label = QLabel(photo.path.name)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setObjectName("title")
            label.setWordWrap(True)
            label.setToolTip(str(photo.path))
            stack.addWidget(label)
            w, h = photo.size
            stack.addWidget(QLabel(f"{w} × {h}   ·   {w*h/1e6:.2f} MP"))
            check = QCheckBox("Keep  ·  Recommended" if i == 0 else "Keep")
            check.setChecked(photo.path in self.choices[page])
            check.toggled.connect(self.sync)
            stack.addWidget(check)
            self.items[photo.path] = (canvas, check)
            self.pool.start(Preview(self.signals, page, photo.path, self.preview))
        self.scroll.setWidget(content)
        self.scroll.verticalScrollBar().setValue(0)
        self.sync()

    def display(self, page, path, image):
        if self.page != page:
            return
        canvas, check = self.items[path]
        self.loading -= 1
        if image is None:
            canvas.setText("Preview unavailable")
            check.setChecked(True)
        else:
            pix = QPixmap.fromImage(image)
            pix = pix.scaled(min(400, canvas.width()), 245, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
            canvas.setPixmap(pix)
        self.sync()

    def sync(self):
        selected = {p for p, (_, box) in self.items.items() if box.isChecked()}
        for _, check in self.items.values():
            flag(check.parentWidget(), "selected", check.isChecked())
        self.choices[self.page] = selected
        self.count.setText(f"  {len(selected)} selected" if selected else "  Select at least one")
        ready = bool(selected) and self.loading == 0
        self.forward.setEnabled(ready)
        self.recommended.setEnabled(ready)

    def export_recommended(self):
        # Unvisited groups already have a default. Back can leave a later group empty.
        for index in range(self.page + 1, len(self.groups)):
            if not self.choices[index]:
                self.choices[index] = {self.groups[index][0].path}
        self.accept()

    def keep_all(self):
        for _, check in self.items.values():
            check.setChecked(True)

    def proceed(self):
        if self.page + 1 == len(self.groups):
            self.accept()
        else:
            self.load(self.page + 1)

    def done(self, result):
        self.pool.clear()
        self.pool.waitForDone()
        super().done(result)
