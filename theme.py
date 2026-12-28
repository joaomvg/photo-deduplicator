"""Shared visual styles and scalable artwork for the desktop app."""
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QLabel

STYLE = """
QWidget { color:#20233c; font-size:14px; }
QWidget#window, QDialog#review {background:#f5f6fb}
QLabel, QCheckBox, QScrollArea, QWidget#grid {background:transparent}
QLabel#heading {font-size:25px; font-weight:700; letter-spacing:-0.6px}
QLabel#title {font-size:16px; font-weight:650}
QLabel#drop {font-size:19px; font-weight:650; letter-spacing:-0.4px}
QLabel#hint, QLabel#cpu {color:#68718a; font-size:13px}
QLabel#cpu {font-size:12px}
QLabel#badge {background:#e2f5ee; color:#166b54; font-size:12px; font-weight:600; padding:7px 12px; border-radius:14px}
QLabel#value {background:#eeecff; color:#5444c5; font-size:12px; font-weight:600; padding:4px 8px; border-radius:6px}
QWidget#panel, QWidget#card {background:white; border:1px solid #e1e4ef; border-radius:16px}
QWidget#card[selected="true"] {border:2px solid #6958e7; background:#f6f5ff}
QWidget#source {background:#fafaff; border:1px dashed #aaa8e0; border-radius:16px}
QWidget#source[active="true"] {background:#e9e7ff; border:2px dashed #6251d7}
QWidget#line {background:#e5e7f2}
QPushButton, QComboBox, QDoubleSpinBox {background:white; border:1px solid #d9deec; border-radius:8px; padding:8px 12px; min-height:18px}
QPushButton {font-weight:550}
QPushButton:hover, QComboBox:hover, QDoubleSpinBox:hover {background:#f5f4ff; border-color:#a89fee}
QPushButton:pressed {background:#eae7ff}
QPushButton#link {background:transparent; color:#5947cc; font-size:13px; border:1px solid transparent; padding:4px 5px}
QPushButton#link:hover {background:#f0edff}
QPushButton:disabled, QDoubleSpinBox:disabled {background:#f5f6fa; color:#8790a8}
QPushButton#main, QPushButton#add {background:#6150da; color:white; border:1px solid #6150da}
QPushButton#main {padding:12px 22px; border-radius:10px; font-weight:600}
QPushButton#main:hover, QPushButton#add:hover {background:#4f3bc3}
QPushButton#main:disabled, QPushButton#add:disabled {background:#dedcf5; border-color:#dedcf5; color:#69658d}
QPushButton:focus, QComboBox:focus, QDoubleSpinBox:focus, QPushButton#link:focus {border:1px solid #8773ff}
QComboBox, QDoubleSpinBox {padding:7px 10px; selection-background-color:#6251d7}
QComboBox::drop-down {border:0; width:27px}
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {border:0; width:20px; margin-right:3px}
QComboBox::down-arrow {image:url("ASSETS/down.svg"); width:12px; height:12px}
QDoubleSpinBox::up-arrow {image:url("ASSETS/up.svg"); width:10px; height:10px}
QDoubleSpinBox::down-arrow {image:url("ASSETS/down.svg"); width:10px; height:10px}
QComboBox QAbstractItemView {background:white; color:#20233c; selection-background-color:#6150da; selection-color:white}
QSlider::groove:horizontal {height:6px; background:#e9eaf4; border-radius:3px}
QSlider::sub-page:horizontal {background:#7361e9; border-radius:3px}
QSlider::handle:horizontal {background:white; border:3px solid #6552dc; width:12px; margin:-6px 0; border-radius:9px}
QSlider::handle:horizontal:disabled {border-color:#cdd0df}
QSlider::sub-page:horizontal:disabled {background:#dfe1ea}
QProgressBar {background:#e4e6f1; border:0; border-radius:3px; max-height:6px}
QProgressBar::chunk {background:#6854e3; border-radius:3px}
QPlainTextEdit {background:#22243d; color:#e4e6ff; border:0; border-radius:10px; padding:9px; font-size:12px}
QCheckBox::indicator {width:17px; height:17px; border:1px solid #acb2cc; border-radius:5px; background:white}
QCheckBox::indicator:checked {image:url("ASSETS/check.svg"); background:#6150da; border-color:#6150da}
QPlainTextEdit QScrollBar:vertical {background:#22243d; width:8px}
QPlainTextEdit QScrollBar::handle:vertical {background:#747699; border-radius:4px; min-height:20px}
QPlainTextEdit QScrollBar::add-line:vertical, QPlainTextEdit QScrollBar::sub-line:vertical {height:0}
QPlainTextEdit QScrollBar::add-page:vertical, QPlainTextEdit QScrollBar::sub-page:vertical {background:transparent}
QCheckBox:checked {color:#5541ca; font-weight:600}
""".replace("ASSETS", Path(__file__).resolve().parent.as_posix())

ICONS = {
    "logo": '<rect width="24" height="24" rx="7" fill="#6150da" stroke="none"/><path d="M5 10v7q0 2 2 2h8"/><rect x="8" y="5" width="11" height="11" rx="2"/><path d="m9 14 3-3 2 2 2-2 3 3"/><circle cx="15.5" cy="8.5" r=".6"/>',
    "photos": '<rect x="3" y="4" width="18" height="16" rx="3"/><circle cx="15" cy="9" r="1.5"/><path d="m3 16 5-5 5 5 3-3 5 5"/>',
    "folder": '<path d="M2 7q0-3 3-3h5l3 3h6q3 0 3 3v7q0 3-3 3H5q-3 0-3-3Z"/><path d="M2 10h20"/>',
    "settings": '<path d="M3 7h4m5 0h9M3 17h9m5 0h4"/><circle cx="9.5" cy="7" r="2.5"/><circle cx="14.5" cy="17" r="2.5"/>',
    "shield": '<path d="M12 2 4 5v6q0 7 8 11 8-4 8-11V5Z"/><path d="m8 12 3 3 5-6"/>',
}

ART = """
<defs>
<linearGradient id="sky" x2="0" y2="1"><stop stop-color="#958aff"/><stop offset=".62" stop-color="#ffb5a2"/><stop offset="1" stop-color="#ffe2ad"/></linearGradient>
<linearGradient id="hill" x2="1" y2="1"><stop stop-color="#6650ca"/><stop offset="1" stop-color="#29276e"/></linearGradient>
<clipPath id="crop"><rect x="47" y="29" width="136" height="96" rx="6"/></clipPath>
</defs>
<ellipse cx="113" cy="148" rx="78" ry="6" fill="#e8e7fa"/>
<g transform="rotate(13 121 83)">
<rect x="55" y="15" width="150" height="122" rx="11" fill="white" stroke="#dddcf4"/>
<rect x="62" y="22" width="136" height="96" rx="6" fill="#98dcd8"/>
<path d="M62 88 117 44 156 82 198 55V117H62" fill="#56aaa9"/>
</g>
<g transform="rotate(-8 115 83)">
<rect x="40" y="22" width="150" height="122" rx="11" fill="#fff" stroke="#d7d4ee"/>
<g clip-path="url(#crop)">
<rect x="47" y="29" width="136" height="96" fill="url(#sky)"/>
<circle cx="143" cy="65" r="18" fill="#fff1bc"/>
<path d="M45 85 77 63 111 88 133 74 168 90 189 68V130H45" fill="#ae77cb"/>
<path d="M45 61 74 81 110 101 155 79 190 96V130H45" fill="#8362d2"/>
<path d="M45 81Q92 97 108 112Q155 85 190 86V130H45" fill="url(#hill)"/>
<path d="M45 113Q70 98 110 113T190 101V130H45" fill="#393580"/>
</g></g>
<path d="m22 27 3 9 9 3-9 3-3 9-3-9-9-3 9-3Zm182 87 2 6 6 2-6 2-2 6-2-6-6-2 6-2Z" fill="#a296f9"/>
"""


def graphic(name, size, color="#6150da"):
    art = name == "art"
    if art:
        color = "none"
    view = "230 165" if art else "24 24"
    body = ART if art else ICONS[name]
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {view}" fill="none" stroke="{color}" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round">{body}</svg>'
    pix = QPixmap(size * 2, round(size * 165 / 230) * 2 if art else size * 2)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    pix.setDevicePixelRatio(2)
    return pix


def illustration(name, size, color="#6150da"):
    item = QLabel()
    item.setPixmap(graphic(name, size, color))
    item.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return item


def flag(widget, name, value):
    if widget.property(name) != value:
        widget.setProperty(name, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()
