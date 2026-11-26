"""Tests for SVG-to-PNG/ICO/ICNS icon generation using resvg-py and Pillow."""

from __future__ import annotations

import struct
from pathlib import Path

from PIL import Image

from desk_apps.icons import ICO_SIZES, generate_icons


def test_generate_icons_from_shelf_svg(repo_root: Path, tmp_path: Path) -> None:
    svg_path = repo_root / "shelf-app" / "icon.svg"
    icons_dir = tmp_path / "icons"
    app_png_path = tmp_path / "app" / "icon.png"

    result = generate_icons(svg_path, icons_dir, app_icon_png_path=app_png_path)

    png_path = result["png"]
    ico_path = result["ico"]
    icns_path = result["icns"]

    assert png_path.is_file()
    assert app_png_path.is_file()
    assert ico_path.is_file()
    assert icns_path.is_file()

    # Verify PNG: 256x256 RGBA
    with Image.open(png_path) as png_img:
        assert png_img.format == "PNG"
        assert png_img.size == (256, 256)
        assert png_img.mode == "RGBA"

    # Verify ICO: valid magic header (00 00 01 00) and multi-size entries
    ico_bytes = ico_path.read_bytes()
    assert ico_bytes[:4] == b"\x00\x00\x01\x00"
    image_count = struct.unpack("<H", ico_bytes[4:6])[0]
    assert image_count == len(ICO_SIZES)
    with Image.open(ico_path) as ico_img:
        assert ico_img.format == "ICO"
        assert set(ICO_SIZES).issubset(set(ico_img.info.get("sizes", set())))

    # Verify ICNS: valid b"icns" header, total length, and non-empty ic07/ic08/ic09 chunks
    icns_bytes = icns_path.read_bytes()
    assert icns_bytes[:4] == b"icns"
    total_len = struct.unpack(">I", icns_bytes[4:8])[0]
    assert total_len == len(icns_bytes)

    offset = 8
    chunks: dict[bytes, bytes] = {}
    while offset < len(icns_bytes):
        chunk_type = icns_bytes[offset : offset + 4]
        chunk_len = struct.unpack(">I", icns_bytes[offset + 4 : offset + 8])[0]
        payload = icns_bytes[offset + 8 : offset + chunk_len]
        chunks[chunk_type] = payload
        offset += chunk_len

    assert set(chunks.keys()) == {b"ic07", b"ic08", b"ic09"}
    for chunk_type, payload in chunks.items():
        assert len(payload) > 8, f"Empty ICNS chunk {chunk_type!r}"
        assert payload.startswith(b"\x89PNG\r\n\x1a\n")
