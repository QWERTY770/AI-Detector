"""Image validation, safe decoding, hashing and upload-size preparation."""
from __future__ import annotations

import base64
import hashlib
import io
import warnings
from dataclasses import asdict, dataclass
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from .errors import InputError

MAX_FILE_BYTES = 60 * 1024 * 1024
MAX_PIXELS = 60_000_000


@dataclass(frozen=True)
class ImageInfo:
    path: str
    filename: str
    data: bytes
    sha256: str
    size_bytes: int
    width: int
    height: int
    format: str
    mode: str
    frames: int
    orientation_applied: bool

    def public_dict(self) -> dict:
        item = asdict(self)
        item.pop("data", None)
        return item


def _open_image(data: bytes):
    try:
        return Image.open(io.BytesIO(data))
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise InputError("unsupported_image", "无法识别为可读取的栅格图片（支持 JPEG、PNG、WebP、TIFF、BMP、GIF 等）。", detail=str(exc)) from exc


def load_image_info(path: str | Path) -> ImageInfo:
    source = Path(path).expanduser()
    if not source.exists():
        raise InputError("file_not_found", f"找不到图片文件：{source}")
    if not source.is_file():
        raise InputError("not_a_file", f"选择的路径不是文件：{source}")
    try:
        size = source.stat().st_size
    except OSError as exc:
        raise InputError("file_unreadable", f"无法访问图片文件：{source}", detail=str(exc)) from exc
    if size <= 0:
        raise InputError("empty_file", "图片文件为空。")
    if size > MAX_FILE_BYTES:
        raise InputError("file_too_large", f"图片超过 {MAX_FILE_BYTES // (1024 * 1024)} MB 的本地限制。")
    try:
        data = source.read_bytes()
    except OSError as exc:
        raise InputError("file_unreadable", f"无法读取图片文件：{source}", detail=str(exc)) from exc
    return _inspect_bytes(source, data)


def _inspect_bytes(source: Path, data: bytes) -> ImageInfo:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with _open_image(data) as image:
                width, height = image.size
                if width <= 0 or height <= 0:
                    raise InputError("invalid_dimensions", "图片尺寸无效。")
                if width * height > MAX_PIXELS:
                    raise InputError("too_many_pixels", f"图片像素数超过本地安全上限（{MAX_PIXELS / 1_000_000:.0f} MP）。")
                fmt = (image.format or "UNKNOWN").upper()
                mode = image.mode
                frames = int(getattr(image, "n_frames", 1) or 1)
                orientation = image.getexif().get(274, 1)
                orientation_applied = orientation not in (None, 1)
                # Load the first frame now so truncated/corrupt files fail early.
                image.load()
    except InputError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise InputError("too_many_pixels", "图片像素数过大，可能有解压炸弹风险，已拒绝解码。", detail=str(exc)) from exc
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise InputError("corrupt_image", "图片文件已损坏或格式不受支持。", detail=str(exc)) from exc
    return ImageInfo(
        path=str(source),
        filename=source.name,
        data=data,
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
        width=width,
        height=height,
        format=fmt,
        mode=mode,
        frames=frames,
        orientation_applied=orientation_applied,
    )


def load_rgb(info: ImageInfo) -> Image.Image:
    """Decode first frame, normalise EXIF rotation and return an RGB copy."""
    try:
        with _open_image(info.data) as image:
            try:
                image.seek(0)
            except Exception:
                pass
            normalised = ImageOps.exif_transpose(image)
            rgb = normalised.convert("RGB")
            rgb.load()
            return rgb.copy()
    except InputError:
        raise
    except Exception as exc:
        raise InputError("decode_failed", "图片解码失败。", detail=str(exc)) from exc


def to_data_url(info: ImageInfo, *, max_side: int = 896, quality: int = 85) -> tuple[str, int]:
    """Downscale to a bounded JPEG and return a data URL plus encoded byte count."""
    image = load_rgb(info)
    try:
        image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=quality)
        encoded = buffer.getvalue()
    finally:
        image.close()
    return "data:image/jpeg;base64," + base64.b64encode(encoded).decode("ascii"), len(encoded)


def to_jpeg(info: ImageInfo, *, max_side: int | None = None, quality: int = 86) -> bytes:
    image = load_rgb(info)
    try:
        if max_side:
            image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=quality)
        return buffer.getvalue()
    finally:
        image.close()


def upload_file(info: ImageInfo, *, max_bytes: int = 8 * 1024 * 1024) -> tuple[bytes, str, str]:
    """Pick original bytes when web services accept them; otherwise normalise.

    The original local filename is never sent. Returns (bytes, mime, mode).
    """
    mime_by_format = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
    if info.format in mime_by_format and len(info.data) <= max_bytes:
        return info.data, mime_by_format[info.format], "original"
    encoded = to_jpeg(info, max_side=1600, quality=90)
    return encoded, "image/jpeg", "normalised_jpeg"

