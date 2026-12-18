from __future__ import annotations

from io import BytesIO

import pytest
from PIL import Image

from aidetector.errors import InputError
from aidetector.imaging import load_image_info, load_rgb, to_data_url, to_jpeg, upload_file

from .conftest import FIXTURES


def test_load_info_and_public_dict_do_not_include_pixels():
    info = load_image_info(FIXTURES / "generated" / "flux2_pro.jpg")
    public = info.public_dict()
    assert public["format"] == "JPEG"
    assert public["width"] == public["height"] == 1024
    assert "data" not in public
    assert len(public["sha256"]) == 64
    assert info.size_bytes == len(info.data)
    rgb = load_rgb(info)
    assert rgb.mode == "RGB"
    assert rgb.size == (1024, 1024)


def test_missing_file():
    with pytest.raises(InputError) as exc:
        load_image_info(FIXTURES / "does-not-exist.png")
    assert exc.value.code == "file_not_found"


def test_non_image_and_empty_files(tmp_path):
    text = tmp_path / "notes.jpg"
    text.write_text("this is not an image", encoding="utf-8")
    with pytest.raises(InputError) as exc:
        load_image_info(text)
    assert exc.value.code == "unsupported_image"
    empty = tmp_path / "empty.png"
    empty.write_bytes(b"")
    with pytest.raises(InputError) as exc:
        load_image_info(empty)
    assert exc.value.code == "empty_file"


def test_truncated_jpeg_is_rejected(tmp_path):
    original = (FIXTURES / "generated" / "flux2_pro.jpg").read_bytes()
    broken = tmp_path / "broken.jpg"
    broken.write_bytes(original[: len(original) // 3])
    with pytest.raises(InputError) as exc:
        load_image_info(broken)
    assert exc.value.code in {"corrupt_image", "unsupported_image"}


def test_data_url_and_jpeg_encoding():
    info = load_image_info(FIXTURES / "generated" / "flux2_pro.jpg")
    data_url, size = to_data_url(info, max_side=512, quality=82)
    assert data_url.startswith("data:image/jpeg;base64,")
    import base64

    decoded = base64.b64decode(data_url.split(",", 1)[1])
    assert len(decoded) == size
    with Image.open(BytesIO(decoded)) as image:
        assert max(image.size) == 512
    encoded = to_jpeg(info, max_side=330, quality=80)
    with Image.open(BytesIO(encoded)) as image:
        assert max(image.size) == 330


def test_upload_keeps_accepted_original_but_normalises_bmp(tmp_path):
    info = load_image_info(FIXTURES / "generated" / "flux2_pro.jpg")
    payload, mime, mode = upload_file(info)
    assert payload == info.data and mime == "image/jpeg" and mode == "original"
    bmp = tmp_path / "sample.bmp"
    Image.open(FIXTURES / "generated" / "flux2_pro.jpg").resize((320, 200)).save(bmp, format="BMP")
    bmp_info = load_image_info(bmp)
    payload, mime, mode = upload_file(bmp_info)
    assert mime == "image/jpeg" and mode == "normalised_jpeg"
    with Image.open(BytesIO(payload)) as image:
        assert image.format == "JPEG"


def test_exif_orientation_is_applied_to_rgb(tmp_path):
    exif = Image.Exif()
    exif[274] = 6  # rotate 90 degrees clockwise for display
    source = tmp_path / "rotated.jpg"
    Image.new("RGB", (80, 30), (120, 80, 40)).save(source, exif=exif)
    info = load_image_info(source)
    assert info.orientation_applied is True
    assert info.width == 80 and info.height == 30
    rgb = load_rgb(info)
    assert rgb.size == (30, 80)


def test_animated_gif_uses_first_frame(tmp_path):
    frames = [Image.new("RGB", (64, 48), color) for color in ((255, 0, 0), (0, 255, 0))]
    source = tmp_path / "two.gif"
    frames[0].save(source, save_all=True, append_images=frames[1:], duration=100, loop=0)
    info = load_image_info(source)
    assert info.frames == 2
    rgb = load_rgb(info)
    assert rgb.getpixel((1, 1))[0] > 200 and rgb.getpixel((1, 1))[1] < 30
    assert load_image_info(source).sha256 == info.sha256

