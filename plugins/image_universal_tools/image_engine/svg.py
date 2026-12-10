"""SVG export from normalized pixels, either embedded or traced."""

import base64
import io
from pathlib import Path
import xml.etree.ElementTree as ET

from PIL import Image


SVG_NAMESPACE = "http://www.w3.org/2000/svg"
XLINK_NAMESPACE = "http://www.w3.org/1999/xlink"
VECTOR_MAX_PIXELS = 4_000_000
ET.register_namespace("", SVG_NAMESPACE)
ET.register_namespace("xlink", XLINK_NAMESPACE)


def save_svg(image, output_path, mode):
    # Rebuild pixels so PNG encoding cannot carry source EXIF/ICC/text metadata.
    clean = Image.frombytes(image.mode, image.size, image.tobytes())
    root = ET.Element(f"{{{SVG_NAMESPACE}}}svg", {
        "version": "1.1",
        "width": str(image.width),
        "height": str(image.height),
        "viewBox": f"0 0 {image.width} {image.height}",
    })
    if mode == "vector" and clean.convert("RGBA").getchannel("A").getbbox() is None:
        pass
    else:
        png = io.BytesIO()
        clean.save(png, format="PNG")
        if mode == "vector":
            import vtracer

            root = ET.fromstring(vtracer.convert_raw_image_to_svg(png.getvalue(), img_format="png"))
            root.set("viewBox", f"0 0 {image.width} {image.height}")
        else:
            ET.SubElement(root, f"{{{SVG_NAMESPACE}}}image", {
                "width": str(image.width),
                "height": str(image.height),
                f"{{{XLINK_NAMESPACE}}}href": "data:image/png;base64," + base64.b64encode(png.getvalue()).decode("ascii"),
            })
    Path(output_path).write_bytes(ET.tostring(root, encoding="utf-8", xml_declaration=True))
