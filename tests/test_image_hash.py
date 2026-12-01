import io
import unittest

from PIL import Image, ImageDraw

from slg_agent.errors import ConfigError
from slg_agent.image_hash import dhash, distance, phash


def _png(color, stripe=False):
    image = Image.new("RGB", (64, 64), color)
    if stripe:
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 0, 31, 63), fill="white")
        draw.rectangle((32, 0, 63, 31), fill="blue")
    buf = io.BytesIO()
    image.save(buf, "PNG")
    return buf.getvalue()


class ImageHashTests(unittest.TestCase):
    def test_dhash_and_phash_distinguish_different_screens(self):
        first = _png("black", stripe=False)
        second = _png("black", stripe=True)
        self.assertEqual(len(dhash(first)), 16)
        self.assertEqual(len(phash(first)), 16)
        self.assertEqual(distance(dhash(first), dhash(first)), 0)
        self.assertGreater(distance(dhash(first), dhash(second)), 0)
        self.assertGreater(distance(phash(first), phash(second)), 0)

    def test_invalid_inputs_raise_config_error(self):
        with self.assertRaises(ConfigError):
            dhash(b"not an image")
        with self.assertRaises(ConfigError):
            phash(b"not an image")
        with self.assertRaises(ConfigError):
            distance("not-hex", "0" * 16)


if __name__ == "__main__":
    unittest.main()
