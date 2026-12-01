"""Shared image annotation, evidence export, and candidate region detectors."""
from __future__ import annotations

import io
import threading
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .detectors import MODEL as DETECTOR_MODEL, model_session
from .errors import ConfigError

_YOLO_LOCK = threading.RLock()
_YOLO_NETS = {}


def same_frame(left, right):
    return (
        left is not None
        and right is not None
        and left.width == right.width
        and left.height == right.height
        and left.png == right.png
    )


def model_frame(frame, click_feedback=None, known_targets=None, feedback_labels=True):
    with Image.open(io.BytesIO(frame.png)) as image:
        image.thumbnail((1280, 1280))
        image = image.convert("RGB")
        draw = ImageDraw.Draw(image)
        if click_feedback:
            x, y = click_feedback["point"]
            x = round(x / max(1, frame.width - 1) * (image.width - 1))
            y = round(y / max(1, frame.height - 1) * (image.height - 1))
            # Draw only on the outgoing model image, never on device/evidence frames.
            radius = max(12, min(28, min(image.size) // 22))
            for color, width in [("#000000", 9), ("#ff453a", 5)]:
                draw.ellipse((x - radius, y - radius, x + radius, y + radius), outline=color, width=width)
                draw.line((x - radius - 12, y, x - 5, y), fill=color, width=width)
                draw.line((x + 5, y, x + radius + 12, y), fill=color, width=width)
                draw.line((x, y - radius - 12, x, y - 5), fill=color, width=width)
                draw.line((x, y + 5, x, y + radius + 12), fill=color, width=width)
            label = "LAST TAP"
            font = ImageFont.load_default(size=max(12, min(24, min(image.size) // 22)))
            bounds = draw.textbbox((0, 0), label, font=font)
            tw, th = bounds[2] - bounds[0], bounds[3] - bounds[1]
            if feedback_labels and image.width >= tw + 8 and image.height >= th + 8:
                left = max(0, min(image.width - tw - 8, x + 18))
                top = max(0, min(image.height - th - 8, y - th - 24 if y > th + 24 else y + 18))
                draw.rectangle((left, top, left + tw + 7, top + th + 7), fill="#101010", outline="#ff453a", width=2)
                draw.text((left + 4 - bounds[0], top + 4 - bounds[1]), label, fill="#ffffff", font=font)
        for index, target in enumerate(known_targets or [], 1):
            nx, ny = target["point"]
            x = round(nx * (image.width - 1))
            y = round(ny * (image.height - 1))
            for color, width in [("#000000", 5), ("#36d7ff", 2)]:
                draw.ellipse((x - 9, y - 9, x + 9, y + 9), outline=color, width=width)
                draw.line((x - 14, y, x + 14, y), fill=color, width=width)
                draw.line((x, y - 14, x, y + 14), fill=color, width=width)
            draw.text((x + 12, y + 3), f"M{index}", fill="#36d7ff", stroke_width=2, stroke_fill="#000000")
        out = io.BytesIO()
        image.save(out, "PNG")
        return type(frame)(out.getvalue(), image.width, image.height)


def save_evidence(frame, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(io.BytesIO(frame.png)) as image:
        image.thumbnail((1600, 1600))
        image.convert("RGB").save(path, "JPEG", quality=85)


def action_trace_frame(frame, action, show_labels=True):
    image = Image.open(io.BytesIO(frame.png)).convert("RGB")
    draw = ImageDraw.Draw(image)

    def point(x, y):
        return round(x * (image.width - 1)), round(y * (image.height - 1))

    if action["type"] == "tap":
        left, top, right, bottom = action["box"]
        start = end = point((left + right) / 2, (top + bottom) / 2)
    elif action["type"] == "swipe":
        x1, y1, x2, y2 = action["path"]
        start, end = point(x1, y1), point(x2, y2)
    else:
        output = io.BytesIO()
        image.save(output, "PNG")
        return type(frame)(output.getvalue(), frame.width, frame.height)
    for color, width in [("#000000", 7), ("#ff453a", 3)]:
        draw.line((*start, *end), fill=color, width=width)
        for x, y in {start, end}:
            draw.ellipse((x - 13, y - 13, x + 13, y + 13), outline=color, width=width)
            draw.line((x - 19, y, x + 19, y), fill=color, width=width)
            draw.line((x, y - 19, x, y + 19), fill=color, width=width)
    if show_labels:
        draw.text(
            (end[0] + 16, end[1] + 12),
            "END" if action["type"] == "swipe" else "TAP",
            fill="#ff453a",
            stroke_width=2,
            stroke_fill="#000000",
        )
    if show_labels and action["type"] == "swipe":
        draw.text(
            (start[0] + 16, start[1] + 12),
            "START",
            fill="#ff453a",
            stroke_width=2,
            stroke_fill="#000000",
        )
    output = io.BytesIO()
    image.save(output, "PNG")
    return type(frame)(output.getvalue(), frame.width, frame.height)


def annotate_regions(frame, regions):
    with Image.open(io.BytesIO(frame.png)) as source:
        image = source.convert("RGB")
    draw = ImageDraw.Draw(image)
    for index, region in enumerate(regions, 1):
        left, top, right, bottom = region["box"]
        bounds = (
            round(left * image.width),
            round(top * image.height),
            round(right * image.width),
            round(bottom * image.height),
        )
        color = "#46e6a5" if region.get("clickable") else "#36d7ff"
        draw.rectangle(bounds, outline=color, width=2)
        region["id"] = f"R{index}"
        draw.text((bounds[0] + 2, bounds[1] + 2), region["id"], fill=color, stroke_width=2, stroke_fill="#000000")
    output = io.BytesIO()
    image.save(output, "PNG")
    return type(frame)(output.getvalue(), frame.width, frame.height)


def detect_yolo_regions(frame, model_path, labels="", confidence=0.25, limit=40):
    if not model_path:
        return []
    try:
        import cv2
        import numpy as np
    except ImportError as exc:
        raise ConfigError('YOLO 区域检测需要安装 vision 依赖：pip install -e ".[vision]"') from exc
    path = Path(model_path).expanduser()
    if path.suffix.lower() != ".onnx" or not path.is_file():
        raise ConfigError("YOLO 模型路径必须指向本机 ONNX 文件")
    names = [name.strip() for name in labels.split(",") if name.strip()]
    try:
        with Image.open(io.BytesIO(frame.png)) as source:
            image = np.asarray(source.convert("RGB"))[:, :, ::-1].copy()
        height, width = image.shape[:2]
        size = 640
        scale = min(size / width, size / height)
        resized = cv2.resize(image, (round(width * scale), round(height * scale)))
        canvas = np.full((size, size, 3), 114, dtype=np.uint8)
        px, py = (size - resized.shape[1]) // 2, (size - resized.shape[0]) // 2
        canvas[py : py + resized.shape[0], px : px + resized.shape[1]] = resized
        stat = path.stat()
        key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
        with _YOLO_LOCK:
            net = _YOLO_NETS.get(key)
            managed = path.name == DETECTOR_MODEL["filename"]
            if net is None:
                net = model_session(path) if managed else cv2.dnn.readNetFromONNX(str(path))
                _YOLO_NETS.clear()
                _YOLO_NETS[key] = net
            blob = cv2.dnn.blobFromImage(canvas, 1 / 255.0, (size, size), swapRB=True, crop=False)
            if managed:
                output = np.asarray(net.run(None, {net.get_inputs()[0].name: blob})[0]).squeeze()
            else:
                net.setInput(blob)
                output = np.asarray(net.forward()).squeeze()
        if output.ndim != 2:
            raise ValueError("expected 2D YOLO output")
        if output.shape[0] < output.shape[1]:
            output = output.T
        boxes, scores, classes = [], [], []
        for row in output:
            if len(row) < 5:
                continue
            class_id = int(np.argmax(row[4:]))
            score = float(row[4 + class_id])
            if score < confidence:
                continue
            cx, cy, bw, bh = map(float, row[:4])
            left = max(0, round((cx - bw / 2 - px) / scale))
            top = max(0, round((cy - bh / 2 - py) / scale))
            right = min(width, round((cx + bw / 2 - px) / scale))
            bottom = min(height, round((cy + bh / 2 - py) / scale))
            if right <= left or bottom <= top:
                continue
            boxes.append([left, top, right - left, bottom - top])
            scores.append(score)
            classes.append(class_id)
        selected = cv2.dnn.NMSBoxes(boxes, scores, confidence, 0.45)
        regions = []
        for index in list(np.asarray(selected).reshape(-1))[:limit]:
            left, top, bw, bh = boxes[int(index)]
            class_id = classes[int(index)]
            regions.append(
                dict(
                    source="yolo",
                    label=names[class_id] if class_id < len(names) else f"class_{class_id}",
                    confidence=round(scores[int(index)], 3),
                    bounds=[left, top, left + bw, top + bh],
                    box=[left / width, top / height, (left + bw) / width, (top + bh) / height],
                    clickable=None,
                )
            )
        return regions
    except ConfigError:
        raise
    except Exception as exc:
        raise ConfigError("YOLO ONNX 推理失败，请检查模型格式和输出结构") from exc


def detect_panel_regions(frame, limit=8):
    """Cheap, model-free candidates: bright flat panels and text blocks."""
    try:
        import cv2
        import numpy as np
    except ImportError as exc:
        raise ConfigError('面板候选检测需要安装 vision 依赖：pip install -e ".[vision]"') from exc
    try:
        with Image.open(io.BytesIO(frame.png)) as source:
            image = np.asarray(source.convert("RGB"))[:, :, ::-1].copy()
        height, width = image.shape[:2]
        if width < 40 or height < 40:
            return []
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
        bright = hsv[:, :, 2]
        saturation = hsv[:, :, 1]
        mask = ((bright > 120) & (saturation < 120)).astype(np.uint8) * 255
        kernel = np.ones((7, 7), np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=3)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8), iterations=2)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        edges = cv2.Canny(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), 80, 180)
        found = []
        for contour in contours:
            left, top, box_width, box_height = cv2.boundingRect(contour)
            if box_width < width * 0.18 or box_height < height * 0.02:
                continue
            if box_width > width * 0.99 or box_height > height * 0.4:
                continue
            if box_width / max(box_height, 1) < 1.2:
                continue
            density = float(edges[top : top + box_height, left : left + box_width].mean()) / 255
            if density < 0.04:
                continue
            found.append((density, left, top, box_width, box_height))
        found.sort(key=lambda item: -(item[3] * item[4]))
        return [
            dict(
                source="panel",
                label="面板/文本块",
                confidence=round(density, 3),
                bounds=[left, top, left + box_width, top + box_height],
                box=[left / width, top / height, (left + box_width) / width, (top + box_height) / height],
                clickable=None,
            )
            for density, left, top, box_width, box_height in found[:limit]
        ]
    except ConfigError:
        raise
    except Exception as exc:
        raise ConfigError("面板候选检测失败") from exc
