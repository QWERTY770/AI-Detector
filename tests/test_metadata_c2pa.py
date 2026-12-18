from __future__ import annotations

import struct
import zlib
from io import BytesIO

from PIL import Image, PngImagePlugin

from aidetector.imaging import load_image_info
from aidetector.metadata import _scan_metadata_containers, inspect_metadata

from .conftest import FIXTURES


def _box(body: bytes = b"c2pa:testmarker") -> bytes:
    return struct.pack(">I", 8 + len(body)) + b"jumb" + body


def _insert_png_chunk(png: bytes, chunk_type: bytes, payload: bytes) -> bytes:
    iend = png.rfind(b"\x00\x00\x00\x00IEND")
    assert iend > 0
    chunk = (
        struct.pack(">I", len(payload))
        + chunk_type
        + payload
        + struct.pack(">I", zlib.crc32(chunk_type + payload) & 0xFFFFFFFF)
    )
    return png[:iend] + chunk + png[iend:]


def _small_png() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (64, 48), (100, 150, 200)).save(buffer, format="PNG")
    return buffer.getvalue()


def _small_jpeg() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (64, 48), (100, 150, 200)).save(buffer, format="JPEG", quality=85)
    return buffer.getvalue()


def _jpeg_with_segment(marker_code: int, payload: bytes) -> bytes:
    jpeg = _small_jpeg()
    segment = b"\xff" + bytes([marker_code]) + struct.pack(">H", len(payload) + 2) + payload
    return jpeg[:2] + segment + jpeg[2:]


def _inspect_bytes(path, data):
    path.write_bytes(data)
    return inspect_metadata(load_image_info(path))


def test_target_png_contains_accidental_c2pa_bytes_only_in_idat():
    """Regression for the 2026-12-18 report False Positive.

    The compressed pixel stream happens to contain the bytes ``C2pA`` at byte
    2,583,549 inside IDAT chunk #315. The PNG has no ancillary metadata chunk
    at all, so no embedded C2PA manifest exists.
    """
    info = load_image_info(FIXTURES / "real" / "20260715165058.png")
    assert info.format == "PNG"
    assert b"C2pA" in info.data  # the coincidental compressed-pixel bytes
    assert info.data.find(b"C2pA") == 2583549
    metadata = inspect_metadata(info)
    c2pa = metadata["fields"]["c2pa"]
    assert c2pa["inspected"] is True
    assert c2pa["container"] == "PNG"
    assert c2pa["container_structures"] == {"IHDR": 1, "IDAT": 595, "IEND": 1}
    assert c2pa["structured_markers"] == []
    assert c2pa["marker_present"] is False
    assert c2pa["trained_algorithmic_media_found"] is False
    assert c2pa["inspection_error"] is None
    assert not any(signal["code"] == "c2pa_marker" for signal in metadata["signals"])
    assert "C2PA/JUMBF 标记" in metadata["summary"] and "未发现结构化" in metadata["summary"]
    assert metadata["evidence"]["level"] == "none"


def test_png_cabx_chunk_with_jumbf_is_structural_marker(tmp_path):
    png = _insert_png_chunk(_small_png(), b"caBX", _box())
    metadata = _inspect_bytes(tmp_path / "signed.png", png)
    c2pa = metadata["fields"]["c2pa"]
    assert c2pa["marker_present"] is True
    assert c2pa["structured_markers"][0]["kind"] == "PNG caBX chunk"
    assert c2pa["structured_markers"][0]["jumbf_box"] is True
    assert c2pa["container_structures"]["caBX"] == 1
    assert any(signal["code"] == "c2pa_marker" for signal in metadata["signals"])
    assert "检测到 C2PA/JUMBF 标记，但未能验证为有效清单" in metadata["summary"]


def test_jpeg_app11_jumbf_is_structural_marker(tmp_path):
    payload = b"JP\x00\x00" + _box()
    metadata = _inspect_bytes(tmp_path / "app11.jpg", _jpeg_with_segment(0xEB, payload))
    c2pa = metadata["fields"]["c2pa"]
    assert c2pa["marker_present"] is True
    assert c2pa["structured_markers"][0]["kind"] == "JPEG APP11 JUMBF box"
    assert c2pa["container_structures"].get("APP11") == 1
    assert any(signal["code"] == "c2pa_marker" for signal in metadata["signals"])


def test_jpeg_comment_mentioning_c2pa_is_not_a_structural_marker(tmp_path):
    comment = b"This is ordinary text: C2PA and JUMBF words but no embedded manifest."
    metadata = _inspect_bytes(tmp_path / "comment.jpg", _jpeg_with_segment(0xFE, comment))
    c2pa = metadata["fields"]["c2pa"]
    assert c2pa["marker_present"] is False
    assert c2pa["structured_markers"] == []
    assert c2pa["container_structures"].get("COM") == 1
    assert not any(signal["code"] == "c2pa_marker" for signal in metadata["signals"])


def test_png_text_mentioning_c2pa_is_not_a_structural_marker(tmp_path):
    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", "This PNG mentions C2PA and JUMBF in a text chunk, not a caBX manifest.")
    buffer = BytesIO()
    Image.new("RGB", (32, 32), (20, 40, 60)).save(buffer, format="PNG", pnginfo=info)
    metadata = _inspect_bytes(tmp_path / "text-only.png", buffer.getvalue())
    c2pa = metadata["fields"]["c2pa"]
    assert c2pa["marker_present"] is False
    assert c2pa["container_structures"].get("tEXt") == 1
    assert not any(signal["code"] == "c2pa_marker" for signal in metadata["signals"])


def test_webp_c2pa_chunk_is_structural_marker_without_pixel_scan():
    box = _box()
    data = (
        b"RIFF" + struct.pack("<I", 4 + 8 + 10 + 8 + len(box)) + b"WEBP"
        + b"VP8X" + struct.pack("<I", 10) + b"\x00" * 10
        + b"C2PA" + struct.pack("<I", len(box)) + box
    )
    info = _scan_metadata_containers(data, "WEBP")
    assert info["inspected"] is True
    assert info["container"] == "WebP"
    assert info["structured_markers"][0]["kind"] == "WebP C2PA chunk"
    assert info["structured_markers"][0]["jumbf_box"] is True


def test_generic_png_idat_with_fake_c2pa_text_is_never_a_marker():
    # A compressed IDAT payload containing the words must not be mistaken for
    # metadata even when the PNG container is otherwise valid.
    png = _small_png()
    # Insert only into an unknown-to-this-parser IDAT-like payload is not
    # possible without invalidating pixels, so exercise the parser directly:
    data = png[:33] + b"C2pA jumb" + png[33:]
    info = _scan_metadata_containers(data, "PNG")
    # The raw bytes are present in the IDAT byte range, but parsed structure is
    # rejected as corrupt/truncated rather than reported as a C2PA marker.
    assert info["structured_markers"] == []
