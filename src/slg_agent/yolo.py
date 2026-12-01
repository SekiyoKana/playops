from __future__ import annotations

import io

from PIL import Image

from .detectors import model_session
from .errors import ConfigError, VisionError


class YoloDetector:
    """Run a static 640px Ultralytics detection export with class-aware NMS."""

    def __init__(self, path, labels):
        self.path, self.labels = path, labels
        self.session = None

    def detect(self, frame, threshold):
        try:
            import cv2
            import numpy as np
        except ImportError as exc:
            raise ConfigError('请安装 vision 依赖以运行 YOLO 适配器') from exc
        try:
            if self.session is None:
                self.session = model_session(self.path)
            with Image.open(io.BytesIO(frame.png)) as source:
                image = np.asarray(source.convert('RGB'))
            height, width = image.shape[:2]
            scale = min(640 / width, 640 / height)
            resized = cv2.resize(image, (max(1, round(width * scale)), max(1, round(height * scale))))
            top, left = (640 - resized.shape[0]) // 2, (640 - resized.shape[1]) // 2
            canvas = np.full((640, 640, 3), 114, np.uint8)
            canvas[top:top + resized.shape[0], left:left + resized.shape[1]] = resized
            blob = cv2.dnn.blobFromImage(canvas, 1 / 255)
            input_name = self.session.get_inputs()[0].name
            output = self.session.run(None, {input_name: blob})[0]
            if output.ndim != 3 or output.shape[:2] != (1, 4 + len(self.labels)) or not np.isfinite(output).all():
                raise ValueError('unexpected detection tensor')
            coordinates, scores = output[0, :4].T, output[0, 4:].T
            detections = []
            classes = scores.argmax(axis=1)
            for class_id, label in enumerate(self.labels):
                boxes, strengths = [], []
                for box, confidence in zip(coordinates[classes == class_id], scores[classes == class_id, class_id]):
                    if confidence < threshold:
                        continue
                    x, y, w, h = map(float, box)
                    if w > 0 and h > 0:
                        boxes.append([x - w / 2, y - h / 2, w, h])
                        strengths.append(float(confidence))
                indices = cv2.dnn.NMSBoxes(boxes, strengths, threshold, .45)
                for index in np.asarray(indices).reshape(-1):
                    x, y, w, h = boxes[index]
                    bounds = tuple(max(0., min(1., value)) for value in (
                        (x - left) / (resized.shape[1]), (y - top) / resized.shape[0],
                        (x + w - left) / resized.shape[1], (y + h - top) / resized.shape[0],
                    ))
                    if bounds[0] < bounds[2] and bounds[1] < bounds[3]:
                        detections.append((label, strengths[index], bounds))
            return detections
        except Exception as exc:
            raise VisionError('YOLO 适配器推理失败，请检查 ONNX 输入、输出与类别索引') from exc
