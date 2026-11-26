"""Cross-platform icon generation from SVG using resvg-py and Pillow."""

from __future__ import annotations

import io
import struct
from pathlib import Path

import resvg_py
from PIL import Image

ICO_SIZES = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
ICNS_CHUNKS = (
    (b"ic07", 128),
    (b"ic08", 256),
    (b"ic09", 512),
)


def _render_svg_image(svg_text: str, size: int) -> Image.Image:
    png_bytes = resvg_py.svg_to_bytes(svg_string=svg_text, width=size, height=size)
    img = Image.open(io.BytesIO(png_bytes)).convert("RGBA")
    if img.size == (size, size):
        return img

    img.thumbnail((size, size), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    offset = ((size - img.width) // 2, (size - img.height) // 2)
    canvas.paste(img, offset, img)
    return canvas


def _image_to_png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _pack_icns(chunks: list[tuple[bytes, bytes]]) -> bytes:
    body = bytearray()
    for chunk_type, payload in chunks:
        if len(chunk_type) != 4:
            raise ValueError(f"Invalid ICNS chunk type: {chunk_type!r}")
        body.extend(chunk_type)
        body.extend(struct.pack(">I", 8 + len(payload)))
        body.extend(payload)

    header = b"icns" + struct.pack(">I", 8 + len(body))
    return header + bytes(body)


def generate_icons(
    svg_path: Path,
    icons_dir: Path,
    app_icon_png_path: Path | None = None,
) -> dict[str, Path]:
    """Render icon.svg into icon.png, icon.ico, and icon.icns."""
    if not svg_path.is_file():
        raise FileNotFoundError(f"SVG icon not found: {svg_path}")

    svg_text = svg_path.read_text(encoding="utf-8")
    icons_dir.mkdir(parents=True, exist_ok=True)

    img_256 = _render_svg_image(svg_text, 256)
    png_path = icons_dir / "icon.png"
    img_256.save(png_path, format="PNG")

    if app_icon_png_path is not None:
        app_icon_png_path.parent.mkdir(parents=True, exist_ok=True)
        img_256.save(app_icon_png_path, format="PNG")

    ico_path = icons_dir / "icon.ico"
    img_256.save(ico_path, format="ICO", sizes=ICO_SIZES)

    icns_chunks: list[tuple[bytes, bytes]] = []
    for chunk_type, dim in ICNS_CHUNKS:
        img_dim = img_256 if dim == 256 else _render_svg_image(svg_text, dim)
        icns_chunks.append((chunk_type, _image_to_png_bytes(img_dim)))

    icns_path = icons_dir / "icon.icns"
    icns_path.write_bytes(_pack_icns(icns_chunks))

    return {
        "png": png_path,
        "ico": ico_path,
        "icns": icns_path,
    }
