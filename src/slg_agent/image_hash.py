"""Perceptual screen hashing utilities shared across navigation, memory, and loop detection."""
from __future__ import annotations

import io
import math
import statistics

from PIL import Image

from .errors import ConfigError

RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS
PHASH_SIZE = 32
PHASH_FACTOR = 8
PHASH_TOLERANCE = 8
DCT_COS = tuple(
    tuple(math.cos(math.pi * (2 * n + 1) * k / (2 * PHASH_SIZE)) for n in range(PHASH_SIZE))
    for k in range(PHASH_SIZE)
)


def dhash(png: bytes, size: int = 8) -> str:
    """64-bit difference hash; robust to small brightness/AA changes."""
    try:
        with Image.open(io.BytesIO(png)) as image:
            image = image.convert("L").resize((size + 1, size), RESAMPLE)
            pixels = image.tobytes()
    except (OSError, ValueError) as e:
        raise ConfigError("Screenshot cannot be decoded for screen matching") from e
    bits = 0
    stride = size + 1
    for row in range(size):
        base = row * stride
        for col in range(size):
            bits = (bits << 1) | (1 if pixels[base + col] > pixels[base + col + 1] else 0)
    return f"{bits:016x}"


def phash(png: bytes, size: int = PHASH_SIZE, factor: int = PHASH_FACTOR) -> str:
    """64-bit perceptual hash from low-frequency DCT coefficients."""
    if size != PHASH_SIZE:
        raise ConfigError("Unsupported pHash size")
    try:
        with Image.open(io.BytesIO(png)) as image:
            image = image.convert("L").resize((size, size), RESAMPLE)
            pixels = image.load()
    except (OSError, ValueError) as e:
        raise ConfigError("Screenshot cannot be decoded for pHash") from e
    rows = []
    for y in range(size):
        row = [pixels[x, y] for x in range(size)]
        rows.append([sum(row[n] * DCT_COS[k][n] for n in range(size)) for k in range(size)])
    coefficients = [[0.0] * size for _ in range(size)]
    for x in range(size):
        column = [rows[y][x] for y in range(size)]
        transformed = [sum(column[n] * DCT_COS[k][n] for n in range(size)) for k in range(size)]
        for k in range(size):
            coefficients[k][x] = transformed[k]
    values = [
        coefficients[y][x]
        for y in range(factor)
        for x in range(factor)
        if not (y == 0 and x == 0)
    ]
    median = statistics.median(values)
    bits = 0
    for value in values:
        bits = (bits << 1) | (1 if value > median else 0)
    return f"{bits:016x}"


def distance(a: str, b: str) -> int:
    try:
        return (int(a, 16) ^ int(b, 16)).bit_count()
    except ValueError as e:
        raise ConfigError("Invalid screen fingerprint") from e
