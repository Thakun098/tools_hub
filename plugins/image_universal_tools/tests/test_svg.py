import base64
import io
from pathlib import Path
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

from PIL import Image, ImageDraw


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from image_engine.converter import convert_image


SVG = "{http://www.w3.org/2000/svg}"
HREF = "{http://www.w3.org/1999/xlink}href"


class SvgConversionTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source.png"
        self.image = Image.new("RGBA", (48, 32), (200, 30, 60, 128))
        exif = Image.Exif()
        exif[270] = "private description"
        self.image.save(self.source, exif=exif)

    def convert(self, **settings):
        output = self.root / "result.svg"
        details = convert_image(str(self.source), str(output), {"format": "SVG", **settings}, 50_000_000)
        self.assertEqual(details["format"], "SVG")
        return output, ET.parse(output).getroot()

    def test_default_embeds_pixels_and_alpha_without_metadata(self):
        output, root = self.convert()
        self.assertEqual(root.tag, SVG + "svg")
        self.assertEqual(root.attrib["viewBox"], "0 0 48 32")
        image = root.find(SVG + "image")
        prefix, encoded = image.attrib[HREF].split(",", 1)
        self.assertEqual(prefix, "data:image/png;base64")
        with Image.open(io.BytesIO(base64.b64decode(encoded, validate=True))) as embedded:
            self.assertEqual(embedded.size, (48, 32))
            self.assertEqual(embedded.tobytes(), self.image.tobytes())
            self.assertFalse(embedded.getexif())
            self.assertFalse(embedded.info)
        self.assertNotIn(b"private description", output.read_bytes())

    def test_selected_background_is_applied_to_embedded_pixels(self):
        _, root = self.convert(background="#ffffff")
        encoded = root.find(SVG + "image").attrib[HREF].split(",", 1)[1]
        with Image.open(io.BytesIO(base64.b64decode(encoded))) as embedded:
            self.assertEqual(embedded.mode, "RGB")
            self.assertEqual(embedded.getpixel((0, 0)), (227, 142, 157))

    def test_vector_contains_paths_instead_of_embedded_image(self):
        image = Image.new("RGBA", (48, 32), (0, 0, 0, 0))
        ImageDraw.Draw(image).rectangle((8, 8, 30, 24), fill=(255, 0, 0, 255))
        image.save(self.source)
        output, root = self.convert(svg_mode="vector")
        self.assertEqual(root.attrib["viewBox"], "0 0 48 32")
        self.assertEqual((root.attrib["width"], root.attrib["height"]), ("48", "32"))
        self.assertIsNone(root.find(SVG + "image"))
        self.assertTrue(root.findall(SVG + "path"))
        self.assertIn('fill="#FF0000"', output.read_text(encoding="utf-8"))

    def test_empty_transparent_image_can_be_vectorized(self):
        Image.new("RGBA", (48, 32), (0, 0, 0, 0)).save(self.source)
        _, root = self.convert(svg_mode="vector")
        self.assertEqual(len(root), 0)
        self.assertEqual(root.attrib["viewBox"], "0 0 48 32")

    def test_vector_limit_rejects_without_resizing_or_writing_output(self):
        Image.new("RGB", (2001, 2000), "red").save(self.source)
        with self.assertRaisesRegex(ValueError, "4,000,000"):
            self.convert(svg_mode="vector")
        self.assertFalse((self.root / "result.svg").exists())

    def test_existing_svg_is_not_overwritten(self):
        output = self.root / "result.svg"
        output.write_bytes(b"original")
        with self.assertRaises(FileExistsError):
            self.convert()
        self.assertEqual(output.read_bytes(), b"original")

    def test_unknown_mode_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "SVG"):
            self.convert(svg_mode="unknown")
        self.assertFalse((self.root / "result.svg").exists())


if __name__ == "__main__":
    unittest.main()
