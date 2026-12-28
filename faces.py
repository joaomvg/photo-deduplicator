"""Offline visible-face detection. No recognition or face embeddings."""
import hashlib
from pathlib import Path
import threading

MODEL = Path(__file__).resolve().parent / "models" / "yunet.onnx"
SHA256 = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
VERSION = "yunet-2023mar-320-640-v1"
MODES = {"off": "Off", "report": "Count faces only", "with": "At least one face",
         "without": "No faces detected", "group": "Two or more faces"}


def overlap(a, b):
    x, y, w, h = a[:4]
    u, v, s, t = b[:4]
    area = max(0, min(x+w, u+s) - max(x, u)) * max(0, min(y+h, v+t) - max(y, v))
    return area / max(1e-12, w*h + s*t - area)


def confirmed_scores(small, large):
    """Match boxes one-to-one. Require a second view for weaker detections."""
    remaining = list(large)
    scores = []
    for box in sorted(small, key=lambda x: -x[-1]):
        match = max(remaining, key=lambda other: overlap(box, other), default=None)
        if match is not None and overlap(box, match) >= .30:
            scores.append(max(box[-1], match[-1]))
            remaining.remove(match)
        elif box[-1] >= .90:
            scores.append(box[-1])
    scores.extend(b[-1] for b in remaining if b[-1] >= .90)
    return sorted(scores, reverse=True)


class FaceScan:
    def __init__(self, mode="report", confidence=.75):
        if mode not in MODES or mode == "off" or not .5 <= confidence <= 1:
            raise ValueError("Choose a face mode and confidence between 0.50 and 1.")
        import cv2
        if hashlib.sha256(MODEL.read_bytes()).hexdigest() != SHA256:
            raise ValueError("YuNet model checksum mismatch")
        self.mode = mode
        self.confidence = confidence
        self.results = {}
        self.filtered = set()
        self.local = threading.local()
        # The outer worker pool already runs multiple images in parallel.
        cv2.setNumThreads(1)
        self._detector()

    def _detector(self):
        import cv2
        if not hasattr(self.local, "detector"):
            self.local.detector = cv2.FaceDetectorYN.create(str(MODEL), "", (320, 320), .5, .3, 5000)
        return self.local.detector

    def detect(self, data):
        import cv2
        import numpy as np
        bgr = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if bgr is None:
            raise ValueError("Could not read the cached face detection preview")
        net = self._detector()
        height, width = bgr.shape[:2]
        views = []
        for side in (320, 640):
            scale = side / max(height, width)
            size = max(1, round(width * scale)), max(1, round(height * scale))
            net.setInputSize(size)
            _, rows = net.detect(cv2.resize(bgr, size))
            boxes = [] if rows is None else [
                (float(x)/size[0], float(y)/size[1], float(w)/size[0], float(h)/size[1],
                 float(rest[-1])) for x, y, w, h, *rest in rows]
            views.append(boxes)
        return confirmed_scores(*views)

    def record(self, path, scores):
        count = sum(score >= self.confidence for score in scores)
        self.results[path] = {"face_count": count, "face_scores": scores}
        if ((self.mode == "with" and not count) or (self.mode == "without" and count)
                or (self.mode == "group" and count < 2)):
            self.filtered.add(path)
        return count
