"""Source-metadata inspection (EXIF, XMP, PNG text, AI generation signatures).

This module reports what the file *says about itself*. Such fields are easy to
forge or strip, so positive hits are treated as strong leads and camera-looking
EXIF is only weak evidence, never proof of human authorship.
"""
from __future__ import annotations

import io
import json
import re
import struct
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import unquote

from PIL import ExifTags, Image

from .c2pa_validator import inspect_c2pa
from .config import ENGINE_BY_ID
from .errors import InputError

SOFTWARE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Midjourney", re.compile(r"\bmidjourney\b", re.I)),
    ("Stable Diffusion / SDXL", re.compile(r"\b(?:stable[\s_-]*diffusion|stablediffusion|sdxl|sd[\s_-]?next|sd[\s_-]?3(?:\.5)?|sd[\s_-]?xl)\b", re.I)),
    ("DALL·E", re.compile(r"\bdall[\s·-]*e\b|\bdalle\b", re.I)),
    ("OpenAI / GPT Image / ChatGPT", re.compile(r"\b(?:openai|chatgpt|gpt[\s_-]?image|gpt[\s_-]?4o|dall[\s·-]*e)\b", re.I)),
    ("FLUX / Black Forest Labs", re.compile(r"\b(?:black[\s_-]*forest[\s_-]*labs|flux(?:\.\d+)?(?:[\s_-]?(?:pro|dev|schnell|max|kontext))?)\b", re.I)),
    ("Adobe Firefly", re.compile(r"\b(?:adobe[\s_-]*firefly|firefly)\b", re.I)),
    ("ComfyUI", re.compile(r"\bcomfyui\b", re.I)),
    ("Automatic1111 / A1111", re.compile(r"\b(?:automatic1111|a1111|stable-diffusion-webui)\b", re.I)),
    ("NovelAI", re.compile(r"\bnovelai\b", re.I)),
    ("InvokeAI", re.compile(r"\binvokeai\b", re.I)),
    ("Fooocus", re.compile(r"\bfooocus\b", re.I)),
    ("Draw Things", re.compile(r"\bdraw[\s_-]*things\b", re.I)),
    ("Leonardo.Ai", re.compile(r"\bleonardo(?:\.ai|[\s_-]*ai)?\b", re.I)),
    ("Ideogram", re.compile(r"\bideogram\b", re.I)),
    ("Recraft", re.compile(r"\brecraft\b", re.I)),
    ("Krea", re.compile(r"\bkrea(?:\.ai)?\b", re.I)),
    ("Qwen-Image / 通义万相", re.compile(r"\bqwen[\s_-]?image\b|通义万相", re.I)),
    ("HunyuanImage / 混元生图", re.compile(r"\bhunyuan[\s_-]?image\b|混元.{0,4}(?:生图|图像)", re.I)),
    ("Seedream / 即梦", re.compile(r"\bseedream\b|\bjimeng\b|\b即梦\b", re.I)),
    ("Imagen", re.compile(r"\bimagen(?:[\s_-]?\d+(?:\.\d+)?)?\b", re.I)),
    ("Nano Banana", re.compile(r"\bnano[\s_-]*banana\b", re.I)),
    ("Gemini image generation", re.compile(r"\bgemini[\s_-]*(?:image|imagen|flash[\s_-]*image|pro[\s_-]*image)\b", re.I)),
    ("Sora", re.compile(r"\bsora\b", re.I)),
    ("Grok Imagine", re.compile(r"\bgrok[\s_-]*imagine\b", re.I)),
    ("ERNIE-Image / 文心一格", re.compile(r"\bernie[\s_-]*image\b|文心一格", re.I)),
]

GENERATION_KEYS = (
    "negative prompt",
    "steps",
    "sampler",
    "scheduler",
    "cfg scale",
    "model hash",
    "denoising strength",
    "clip skip",
    "sampler_name",
)

INTERESTING_EXIF = {
    "Make", "Model", "Software", "Artist", "Copyright", "DateTime", "DateTimeOriginal",
    "DateTimeDigitized", "ImageDescription", "UserComment", "HostComputer", "LensModel",
    "LensMake", "ExposureTime", "FNumber", "ISOSpeedRatings", "PhotographicSensitivity",
    "RecommendedExposureIndex", "FocalLength", "FocalLengthIn35mmFilm", "Flash",
    "WhiteBalance", "MeteringMode", "SceneCaptureType", "ExifVersion", "ColorSpace",
    "BodySerialNumber", "LensSerialNumber", "OffsetTimeOriginal", "SubsecTimeOriginal",
    "ExposureProgram", "ExposureMode", "DigitalZoomRatio", "XPComment", "XPAuthor",
    "XPTitle", "XPTopic", "Rating", "Orientation", "XResolution", "YResolution",
    "ResolutionUnit",
}

EXPOSURE_FIELDS = {
    "ExposureTime", "FNumber", "ISOSpeedRatings", "PhotographicSensitivity", "FocalLength",
    "FocalLengthIn35mmFilm", "ExposureProgram", "ShutterSpeedValue", "ApertureValue",
    "BrightnessValue", "LensModel",
}

CAMERA_LABELS = {
    "Make": "厂商", "Model": "机型", "Software": "软件", "LensModel": "镜头",
    "ExposureTime": "曝光时间", "FNumber": "光圈", "ISOSpeedRatings": "ISO",
    "FocalLength": "焦距", "DateTimeOriginal": "拍摄时间",
}


def _plain(value: Any, depth: int = 0) -> Any:
    if depth > 3:
        return str(value)[:240]
    if value is None or isinstance(value, (bool, int, float, str)):
        return value[:1200] if isinstance(value, str) else value
    if isinstance(value, bytes):
        try:
            text = value.decode("utf-8")
            if text.isprintable() or "\n" in text:
                return text[:1200]
        except Exception:
            pass
        printable = bytes(c for c in value if 32 <= c < 127)
        return printable.decode("ascii", errors="replace")[:500] if len(printable) >= 4 else f"<{len(value)} bytes>"
    if isinstance(value, (list, tuple)):
        return [_plain(item, depth + 1) for item in value[:20]]
    if isinstance(value, dict):
        return {str(k): _plain(v, depth + 1) for k, v in list(value.items())[:25]}
    try:
        f = float(value)
        if f == f and abs(f) != float("inf"):
            return round(f, 6)
    except Exception:
        pass
    return str(value)[:600]


def _decode_bytes(name: str, value: bytes) -> str:
    if name.startswith("XP"):
        try:
            return value.decode("utf-16le", errors="replace").rstrip("\x00")
        except Exception:
            pass
    if name == "UserComment":
        # EXIF UserComment has an 8-byte character-code header.
        for prefix, codec in ((b"ASCII\x00\x00\x00", "ascii"), (b"UNICODE\x00", "utf-16"), (b"\x00\x00\x00\x00\x00\x00\x00\x00", "utf-8")):
            if value.startswith(prefix):
                raw = value[len(prefix):]
                try:
                    return raw.decode(codec, errors="replace").rstrip("\x00")
                except Exception:
                    break
    for codec in ("utf-8", "gb18030", "latin-1"):
        try:
            return value.decode(codec).rstrip("\x00")
        except Exception:
            continue
    return f"<{len(value)} bytes>"


def _extract_exif(image: Image.Image) -> tuple[dict[str, Any], bool]:
    try:
        raw = image.getexif()
    except Exception:
        return {}, False
    if not raw:
        return {}, False
    flattened: list[tuple[str, Any]] = []

    def add_mapping(mapping: dict, prefix: str = "") -> None:
        for tag, value in mapping.items():
            name = ExifTags.TAGS.get(tag, getattr(tag, "name", str(tag)))
            name = str(name)
            if isinstance(value, bytes):
                value = _decode_bytes(name, value)
            flattened.append((name, value))

    add_mapping(dict(raw))
    for ifd_id, label in ((34665, "Exif"), (34853, "GPS")):
        try:
            sub = raw.get_ifd(ifd_id)
            if sub:
                add_mapping(dict(sub), label)
        except Exception:
            continue
    fields: dict[str, Any] = {}
    for name, value in flattened:
        if name in INTERESTING_EXIF or name in EXPOSURE_FIELDS or name in {"GPSLatitude", "GPSLongitude"}:
            if name in {"GPSLatitude", "GPSLongitude"}:
                continue  # location is irrelevant and should not be copied into reports
            fields[name] = _plain(value)
    return fields, bool(fields)


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _extract_xmp(payloads: list[tuple[str, bytes]], image: Image.Image) -> tuple[dict[str, Any], bool]:
    raw_candidates: list[bytes] = []
    try:
        for key, value in image.info.items():
            if isinstance(value, (bytes, str)) and ("xmp" in str(key).lower() or str(value).lstrip().startswith(("<x:xmpmeta", "<?xpacket"))):
                if isinstance(value, str):
                    value = value.encode("utf-8", errors="ignore")
                if b"<x:xmpmeta" in value or b"<rdf:RDF" in value:
                    raw_candidates.append(value)
    except Exception:
        pass
    # Only metadata containers are searched for XMP. IDAT/image entropy data
    # must never be treated as a metadata container.
    for _label, payload in payloads:
        for match in re.finditer(rb"<x:xmpmeta[\s\S]*?</x:xmpmeta>", payload):
            raw_candidates.append(match.group(0))
    fields: dict[str, Any] = {}
    seen: set[bytes] = set()
    for raw in raw_candidates[:4]:
        if raw in seen:
            continue
        seen.add(raw)
        try:
            root = ET.fromstring(raw.decode("utf-8", errors="ignore").strip())
        except Exception:
            continue
        for element in root.iter():
            name = _local_name(str(element.tag))
            candidates = [name] + [_local_name(str(k)) for k in element.attrib]
            if any(
                token in candidate
                for candidate in candidates
                for token in ("CreatorTool", "DigitalSourceType", "History", "Software", "Generator", "Producer", "Credit", "Marked", "Manifest", "Agent", "Make", "Model", "Creator")
            ):
                text = (element.text or "").strip()
                if text:
                    current = fields.setdefault(name, [])
                    if text not in current:
                        current.append(text[:700])
                # Attributes such as Iptc4xmpExt:DigitalSourceType are where
                # IPTC provenance usually lives; store under the attribute's
                # own local name rather than under rdf:Description.
                for k, v in element.attrib.items():
                    attr_name = _local_name(str(k))
                    if any(token in attr_name for token in ("DigitalSourceType", "CreatorTool", "SoftwareAgent", "Marked", "Make", "Model", "Action", "Value")):
                        current = fields.setdefault(attr_name, [])
                        text_value = str(v).strip()
                        if text_value and text_value not in current:
                            current.append(text_value[:700])
    return {k: v[:8] for k, v in fields.items()}, bool(fields)


def _match_ai_software(fields: dict[str, Any], png_text: dict[str, str], xmp: dict[str, Any]) -> list[dict[str, str]]:
    sources: list[tuple[str, str]] = []
    for key, value in fields.items():
        if isinstance(value, str):
            sources.append((f"EXIF:{key}", value))
    for key, value in png_text.items():
        # Prompt/parameters/workflow chunks describe image content, not the
        # authoring application. Only inspect fields that name a tool/creator.
        if re.search(r"software|creator|generator|producer|application|agent|tool", key, re.I) and not re.search(
            r"prompt|parameters|workflow|description", key, re.I
        ):
            sources.append((f"文本:{key}", value))
    for key, values in xmp.items():
        for value in values:
            sources.append((f"XMP:{key}", str(value)))
    # Do not run the AI-software regex over every visible pixel/prompt keyword;
    # only textual metadata fields are evidence here.
    hits: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for field, value in sources:
        if not value or len(value) > 20000:
            continue
        for name, pattern in SOFTWARE_PATTERNS:
            try:
                match = pattern.search(value)
            except Exception:
                continue
            if match:
                key = (name, field)
                if key in seen:
                    continue
                seen.add(key)
                start = max(0, match.start() - 32)
                excerpt = re.sub(r"\s+", " ", value[start : match.end() + 48]).strip()
                hits.append({"software": name, "field": field, "match": match.group(0), "excerpt": excerpt[:180]})
    return hits


def _generation_parameters(png_text: dict[str, str], xmp: dict[str, Any], fields: dict[str, Any], comment: str | None) -> list[dict[str, str]]:
    sources: list[tuple[str, str]] = [(f"文本:{k}", v) for k, v in png_text.items() if isinstance(v, str)]
    for key, values in xmp.items():
        for value in values:
            if isinstance(value, str):
                sources.append((f"XMP:{key}", value))
    for key in ("UserComment", "ImageDescription", "Software", "XPComment"):
        if isinstance(fields.get(key), str):
            sources.append((f"EXIF:{key}", fields[key]))
    if comment:
        sources.append(("注释", comment))
    hits: list[dict[str, str]] = []
    for field, value in sources:
        low = value.lower()
        matched_names: list[str] = []
        if '"class_type"' in low or ('"ksampler"' in low and '"inputs"' in low) or ("comfyu" in low and "ksampler" in low):
            matched_names.append("ComfyUI 工作流 JSON")
        else:
            found = []
            for key in GENERATION_KEYS:
                if re.search(r"(?im)(?:^|[\n,;{:]\s*)\"" + re.escape(key) + r"\"\s*:", low):
                    found.append(key)
                elif re.search(r"(?im)(?:^|[\n,;])\s*" + re.escape(key) + r"\s*[:=]", low):
                    found.append(key)
            strong_core = {"negative prompt", "steps", "cfg scale", "model hash", "denoising strength", "clip skip"}
            if any(k in found for k in ("negative prompt", "cfg scale", "model hash", "denoising strength")) or (
                "steps" in found and "sampler" in found
            ) or ("steps" in found and "scheduler" in found):
                pretty = {"negative prompt": "Negative prompt", "steps": "Steps", "sampler": "Sampler", "scheduler": "Scheduler", "cfg scale": "CFG scale", "model hash": "Model hash", "denoising strength": "Denoising strength", "clip skip": "Clip skip", "sampler_name": "sampler_name"}
                matched_names.extend(pretty.get(k, k) for k in found if k in GENERATION_KEYS)
            elif "sampler_name" in found and "scheduler" in found:
                matched_names.append("sampler_name / scheduler")
        if matched_names:
            preview = re.sub(r"\s+", " ", value).strip()
            hits.append({"field": field, "matched": ", ".join(dict.fromkeys(matched_names))[:220], "excerpt": preview[:260]})
    return hits


def _metadata_evidence(level: str, has_camera: bool, software_hits: list, param_hits: list, provenance_type: str | None) -> dict[str, Any]:
    mapping = {
        "generation_parameters": (0.97, 1.0, "检测到生成管线参数，强烈提示 AI 生成或 AI 后期"),
        "ai_provenance": (0.97, 1.0, "检测到 AI 数字源类型/来源断言"),
        "ai_software": (0.91, 0.85, "检测到 AI 生成工具署名"),
        "camera_metadata": (0.20, 0.5, "仅检测到相机/拍摄 EXIF，属于可被复制的弱证据"),
        "none": (None, 0.0, "未检测到可用的来源证据"),
    }
    probability, multiplier, label = mapping[level]
    return {
        "level": level,
        "label": label,
        "ai_probability": probability,
        "group_multiplier": multiplier,
        "provenance_type": provenance_type,
        "conflicting_camera_fields": bool(has_camera and level in {"generation_parameters", "ai_provenance", "ai_software"}),
    }


MAX_METADATA_PAYLOAD_BYTES = 4 * 1024 * 1024


def _add_payload(payloads: list[tuple[str, bytes]], label: str, payload: bytes) -> None:
    if len(payload) <= MAX_METADATA_PAYLOAD_BYTES and len(payloads) < 512:
        payloads.append((label, payload))


def _jumbf_box_in_payload(payload: bytes) -> bool:
    """True only for a plausible JUMBF box (4-byte length + 'jumb')."""
    search_end = min(len(payload), 512)
    for match in re.finditer(b"jumb", payload[:search_end]):
        start = match.start()
        if start >= 4:
            size = int.from_bytes(payload[start - 4 : start], "big")
            if 8 <= size <= 256 * 1024 * 1024:
                return True
    return False


def _scan_png_container(data: bytes) -> tuple[list[dict[str, Any]], list[tuple[str, bytes]], dict[str, int], str | None]:
    markers: list[dict[str, Any]] = []
    payloads: list[tuple[str, bytes]] = []
    counts: dict[str, int] = {}
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return markers, payloads, counts, "invalid_png_signature"
    pos = 8
    seen_iend = False
    while pos + 12 <= len(data):
        length = int.from_bytes(data[pos : pos + 4], "big")
        if length > len(data) - pos - 12:
            return markers, payloads, counts, "truncated_or_invalid_png_chunk"
        chunk_type = data[pos + 4 : pos + 8]
        name = chunk_type.decode("latin1")
        counts[name] = counts.get(name, 0) + 1
        payload = data[pos + 8 : pos + 8 + length]
        # IDAT is zlib-compressed pixel data. It is never searched for text.
        if chunk_type == b"caBX":
            markers.append({
                "kind": "PNG caBX chunk",
                "chunk_type": "caBX",
                "offset": pos,
                "size": length,
                "jumbf_box": _jumbf_box_in_payload(payload),
            })
            _add_payload(payloads, "C2PA:PNG:caBX", payload)
        elif chunk_type in {b"tEXt", b"zTXt", b"iTXt", b"eXIf"}:
            _add_payload(payloads, "PNG:" + name, payload)
        pos += 12 + length
        if chunk_type == b"IEND":
            seen_iend = True
            break
    if not seen_iend:
        return markers, payloads, counts, "missing_png_iend"
    return markers, payloads, counts, None


def _scan_jpeg_container(data: bytes) -> tuple[list[dict[str, Any]], list[tuple[str, bytes]], dict[str, int], str | None]:
    markers: list[dict[str, Any]] = []
    payloads: list[tuple[str, bytes]] = []
    counts: dict[str, int] = {}
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return markers, payloads, counts, "invalid_jpeg_soi"
    pos = 2
    steps = 0
    while pos + 2 <= len(data) and steps < 65536:
        steps += 1
        if data[pos] != 0xFF:
            return markers, payloads, counts, "invalid_jpeg_marker"
        while pos < len(data) and data[pos] == 0xFF:
            pos += 1
        if pos >= len(data):
            break
        code = data[pos]
        pos += 1
        if code == 0xDA:  # Start of Scan: entropy-coded pixels follow; never scan them.
            counts["SOS"] = counts.get("SOS", 0) + 1
            break
        if code == 0xD9:
            counts["EOI"] = counts.get("EOI", 0) + 1
            break
        if code in (0x01,) or 0xD0 <= code <= 0xD8:
            continue
        if pos + 2 > len(data):
            return markers, payloads, counts, "truncated_jpeg_segment"
        length = int.from_bytes(data[pos : pos + 2], "big")
        if length < 2 or pos + length > len(data):
            return markers, payloads, counts, "invalid_jpeg_segment_length"
        segment_start = pos - 2
        payload = data[pos + 2 : pos + length]
        pos += length
        if 0xE0 <= code <= 0xEF or code == 0xFE:
            name = f"APP{code - 0xE0}" if code != 0xFE else "COM"
            counts[name] = counts.get(name, 0) + 1
            # C2PA in JPEG is carried in APP11 (0xFFEB) JUMBF boxes. Entropy
            # data and unrelated APP segments never become structural markers.
            is_c2pa_jumbf = code == 0xEB and _jumbf_box_in_payload(payload)
            _add_payload(payloads, ("C2PA:" if is_c2pa_jumbf else "") + "JPEG:" + name, payload)
            if is_c2pa_jumbf:
                markers.append({
                    "kind": "JPEG APP11 JUMBF box",
                    "marker": "APP11",
                    "offset": segment_start,
                    "size": length,
                })
    else:
        if pos + 2 > len(data):
            return markers, payloads, counts, "no_jpeg_scan_segment"
    return markers, payloads, counts, None


def _scan_webp_container(data: bytes) -> tuple[list[dict[str, Any]], list[tuple[str, bytes]], dict[str, int], str | None]:
    markers: list[dict[str, Any]] = []
    payloads: list[tuple[str, bytes]] = []
    counts: dict[str, int] = {}
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return markers, payloads, counts, "invalid_webp_riff_header"
    pos = 12
    while pos + 8 <= len(data):
        fourcc = data[pos : pos + 4]
        length = int.from_bytes(data[pos + 4 : pos + 8], "little")
        end = pos + 8 + length
        if end > len(data):
            return markers, payloads, counts, "truncated_webp_chunk"
        name = fourcc.decode("latin1")
        counts[name.strip() or name] = counts.get(name.strip() or name, 0) + 1
        payload = data[pos + 8 : end]
        upper = fourcc.upper()
        if upper in {b"C2PA", b"JUMB", b"JUMBF"}:
            markers.append({
                "kind": "WebP " + name.strip() + " chunk",
                "chunk_type": name.strip(),
                "offset": pos,
                "size": length,
                "jumbf_box": _jumbf_box_in_payload(payload),
            })
            _add_payload(payloads, "C2PA:WebP:" + name.strip(), payload)
        elif fourcc in {b"XMP ", b"EXIF"}:
            _add_payload(payloads, "WebP:" + name.strip(), payload)
        pos = end + (length & 1)
    return markers, payloads, counts, None


def _scan_metadata_containers(data: bytes, fmt: str) -> dict[str, Any]:
    """Parse container metadata blocks only; never substring-scan pixel data.

    Supported structural C2PA carriers:
      * PNG  — ancilliary ``caBX`` chunk (JUMBF manifest)
      * JPEG — APP11 (``0xFFEB``) segment carrying a JUMBF box
      * WebP — RIFF ``C2PA`` chunk
    Other formats are reported as not structurally inspected (no false claim).
    """
    fmt_upper = (fmt or "").upper()
    if fmt_upper == "PNG":
        markers, payloads, counts, error = _scan_png_container(data)
        container = "PNG"
    elif fmt_upper == "JPEG":
        markers, payloads, counts, error = _scan_jpeg_container(data)
        container = "JPEG"
    elif fmt_upper == "WEBP":
        markers, payloads, counts, error = _scan_webp_container(data)
        container = "WebP"
    else:
        return {
            "inspected": False,
            "container": fmt_upper or "UNKNOWN",
            "structured_markers": [],
            "container_structures": {},
            "scan_scope": "unsupported container for structural C2PA inspection",
            "inspection_error": None,
            "_payloads": [],
        }
    return {
        "inspected": error is None,
        "container": container,
        "structured_markers": markers,
        "container_structures": counts,
        "scan_scope": "parsed container metadata segments only; compressed pixel data and entropy-coded scans excluded",
        "inspection_error": error,
        "_payloads": payloads,
    }


def inspect_metadata(info: Any) -> dict:
    """Return a JSON-safe metadata inspection plus normalised evidence."""
    data: bytes = info.data
    fields: dict[str, Any] = {}
    xmp_fields: dict[str, Any] = {}
    png_text: dict[str, str] = {}
    comment: str | None = None
    container = _scan_metadata_containers(data, str(getattr(info, "format", "") or ""))
    metadata_payloads: list[tuple[str, bytes]] = container.pop("_payloads", [])
    structured_markers = container.get("structured_markers", [])
    try:
        c2pa_result = inspect_c2pa(getattr(info, "path", ""))
    except Exception as exc:
        c2pa_result = {
            "validator": {"name": "c2pa-python", "available": False, "mode": "local_native"},
            "manifest_present": False, "validation_state": None, "cryptographically_valid": None,
            "signer_trusted": None, "signer_trust": "unknown", "validation_status": [],
            "failure_codes": [], "success_codes": [], "informational_codes": [],
            "active_manifest_label": None, "active_manifest": None, "manifests": [],
            "ai_generated_declared": False, "verified_ai_declaration": False,
            "embedded": None, "read_error": {"type": type(exc).__name__, "message": str(exc)[:240]},
            "note": "C2PA 验证器发生未预期错误。",
        }
    try:
        with Image.open(io.BytesIO(data)) as image:
            fields, _ = _extract_exif(image)
            try:
                xmp_fields, _ = _extract_xmp(metadata_payloads, image)
            except Exception:
                xmp_fields = {}
            for key, value in getattr(image, "info", {}).items():
                if isinstance(value, bytes):
                    if key == "comment":
                        comment = value.decode("utf-8", errors="replace").rstrip("\x00")[:1500]
                    continue
                if isinstance(value, str):
                    key_text = str(key)
                    low_key = key_text.lower()
                    if low_key in {"exif", "xmp", "xml:com.adobe.xmp", "icc_profile", "photoshop", "adobe", "adobe cmm"}:
                        continue
                    if "xmp" in low_key:
                        continue
                    value_text = value.strip()
                    if not value_text:
                        continue
                    if len(png_text) < 35:
                        png_text[key_text[:100]] = value_text[:4000]
    except Exception:
        # ImageInfo already validated decodability, but malformed optional
        # metadata must never take down a scan.
        pass
    validator_available = bool(c2pa_result.get("validator", {}).get("available"))
    native_manifest = bool(c2pa_result.get("manifest_present"))
    c2pa_valid = c2pa_result.get("cryptographically_valid")
    signer_trusted = c2pa_result.get("signer_trusted")
    verified_c2pa_ai = bool(c2pa_result.get("verified_ai_declaration"))
    active_c2pa = c2pa_result.get("active_manifest") if isinstance(c2pa_result.get("active_manifest"), dict) else {}
    active_matched_types = active_c2pa.get("matched_ai_source_types") or []
    # Scan only parsed metadata payloads (PNG text, JPEG APPn/COM, WebP/XMP/EXIF);
    # never raw IDAT, JPEG entropy scans or arbitrary bytes. C2PA JUMBF payloads
    # are handled by the native validator instead of raw token matching, so a
    # tampered manifest cannot create a false AI-provenance hit.
    scan_payloads = [
        payload for label, payload in metadata_payloads
        if not (validator_available and label.startswith("C2PA:"))
    ]
    metadata_lower = b"\n".join(scan_payloads).lower()
    text_source_type_hit = False
    for token in (b"trainedalgorithmicmedia", b"compositewithtrainedalgorithmicmedia"):
        if token in metadata_lower:
            text_source_type_hit = True
            break
    if not text_source_type_hit:
        for value in list(xmp_fields.values()) + list(png_text.values()):
            texts = value if isinstance(value, list) else [value]
            if any("trainedalgorithmicmedia" in str(v).lower() for v in texts if isinstance(v, str)):
                text_source_type_hit = True
                break
    ai_source_type_hit = text_source_type_hit or verified_c2pa_ai
    software_hits = _match_ai_software(fields, png_text, xmp_fields)
    param_hits = _generation_parameters(png_text, xmp_fields, fields, comment)
    has_camera = bool((fields.get("Make") or fields.get("Model")) and any(k in fields for k in EXPOSURE_FIELDS))
    signals: list[dict[str, str]] = []
    if param_hits:
        for hit in param_hits:
            signals.append({
                "code": "generation_parameters", "severity": "ai_strong",
                "label": f"检测到生成参数（{hit['field']}：{hit['matched']}）",
                "evidence": hit["excerpt"],
            })
    if verified_c2pa_ai:
        actions = active_c2pa.get("actions") or []
        action_text = "；".join(
            f"{item.get('action') or '?'} {('[' + item.get('digital_source_type') + ']') if item.get('digital_source_type') else ''}".strip()
            for item in actions[:5]
        )[:520]
        signals.append({
            "code": "c2pa_ai_provenance", "severity": "ai_provenance",
            "label": "C2PA 内容凭证声明 AI/算法生成（密码学验证通过）",
            "evidence": (
                f"validation_state={c2pa_result.get('validation_state')}；"
                f"signer_trust={c2pa_result.get('signer_trust')}；"
                f"digitalSourceType={', '.join(active_matched_types) or 'algorithmicMedia'}；"
                f"claim_generator={active_c2pa.get('claim_generator') or '—'}；actions={action_text or '—'}"
            )[:900],
        })
    elif text_source_type_hit:
        signals.append({
            "code": "ai_source_type", "severity": "ai_provenance",
            "label": "检测到 trainedAlgorithmicMedia 数字源类型断言",
            "evidence": "出现在 XMP/图像元数据的文本中；不是经过验证的 C2PA 声明。",
        })
    for hit in software_hits[:8]:
        signals.append({
            "code": "ai_software", "severity": "ai_software",
            "label": f"来源字段提及 AI 工具：{hit['software']}",
            "evidence": f"{hit['field']}：…{hit['excerpt']}…",
        })
    if has_camera:
        camera_bits = [f"{CAMERA_LABELS.get(k, k)}={fields[k]}" for k in ("Make", "Model", "ExposureTime", "FNumber", "ISOSpeedRatings", "FocalLength", "LensModel") if k in fields]
        signals.append({
            "code": "camera_exif", "severity": "camera_weak",
            "label": "检测到相机/曝光 EXIF 字段（弱证据，可被编辑或复用）",
            "evidence": "；".join(camera_bits)[:450],
        })
    if native_manifest and c2pa_valid:
        if not verified_c2pa_ai:
            signals.append({
                "code": "c2pa_valid_manifest", "severity": "info",
                "label": "检测到有效 C2PA 内容凭证（未声明 AI/算法生成）",
                "evidence": (
                    f"validation_state={c2pa_result.get('validation_state')}；signer_trust={c2pa_result.get('signer_trust')}；"
                    f"claim_generator={active_c2pa.get('claim_generator') or '—'}"
                )[:700],
            })
    elif native_manifest and c2pa_valid is False:
        signals.append({
            "code": "c2pa_validation_failed", "severity": "warning",
            "label": "检测到 C2PA 清单，但密码学/内容哈希验证失败",
            "evidence": (
                f"validation_state={c2pa_result.get('validation_state')}；"
                f"failure_codes={', '.join(c2pa_result.get('failure_codes') or []) or '—'}。"
                "内容可能被修改或签名无效，清单中的声明不作为 AI 来源证据。"
            )[:700],
        })
    elif structured_markers or (not native_manifest and c2pa_result.get("read_error")):
        marker_bits = "；".join(
            f"{item.get('kind', 'C2PA container')} @ offset {item.get('offset')}" for item in structured_markers[:4]
        )
        read_error = c2pa_result.get("read_error") or {}
        signals.append({
            "code": "c2pa_marker", "severity": "info",
            "label": "检测到 C2PA/JUMBF 标记，但未能由验证器读取有效清单",
            "evidence": (
                f"{marker_bits or '无结构化容器标记'}；"
                f"validator_error={read_error.get('type') or '—'}：{read_error.get('message') or '—'}。"
                "不能据此确认作者、来源或 AI 属性。"
            )[:700],
        })
    if param_hits:
        level, provenance_type = "generation_parameters", None
    elif ai_source_type_hit:
        level = "ai_provenance"
        provenance_type = (
            ", ".join(active_matched_types) or "algorithmicMedia" if verified_c2pa_ai else "trainedAlgorithmicMedia"
        )
    elif software_hits:
        level = "ai_software"
        provenance_type = software_hits[0]["software"]
    elif has_camera:
        level, provenance_type = "camera_metadata", "camera_exif"
    else:
        level, provenance_type = "none", None
    evidence = _metadata_evidence(level, has_camera, software_hits, param_hits, provenance_type)
    if evidence["conflicting_camera_fields"]:
        evidence["note"] = "AI 来源标记与相机 EXIF 同时出现：可能是真实照片经过生成式 AI 编辑、生成器写入伪相机字段，或来源元数据混用。"
    elif has_camera:
        evidence["note"] = "相机字段只能说明文件声称的拍摄设备；社交媒体会剥离元数据，AI 图也可复制 EXIF。"
    elif level == "none":
        if native_manifest and c2pa_valid:
            evidence["note"] = "C2PA 清单密码学有效但未声明 AI/算法生成；它只说明签名者签署了这些声明，既不是人工创作的证明，也不排除 AI 参与。"
        elif native_manifest and c2pa_valid is False:
            evidence["note"] = "C2PA 清单存在但验证失败，其中的声明不能作为来源证据。"
        else:
            evidence["note"] = "元数据缺失是中性证据：平台转发、截图、压缩和导出都可能清除来源信息。"
    elif level == "ai_provenance" and verified_c2pa_ai:
        evidence["note"] = (
            "C2PA 清单的密码学签名与数据哈希验证通过"
            + ("，且签名者受信任。" if signer_trusted else "，但签名者未被当前信任锚认可（Valid ≠ Trusted）。")
            + " 这证明声明与当前内容的一致性，不等于声明内容在事实层面必然正确。"
        )
    else:
        evidence["note"] = "来源字段可被伪造或局部编辑，仍应结合像素证据与独立检测器。"
    if level == "generation_parameters":
        summary = "元数据中检测到生成管线参数（如采样器/步数/CFG 或工作流）。"
    elif level == "ai_provenance":
        if verified_c2pa_ai:
            summary = (
                f"C2PA 内容凭证声明 AI/算法生成（validation_state={c2pa_result.get('validation_state')}；"
                f"签名者信任={c2pa_result.get('signer_trust')}；digitalSourceType={', '.join(active_matched_types) or 'algorithmicMedia'}）。"
            )
        else:
            summary = "元数据中检测到 trainedAlgorithmicMedia 数字源类型断言（非已验证 C2PA 声明）。"
    elif level == "ai_software":
        summary = f"元数据中的制作工具字段提及 AI 工具：{software_hits[0]['software']}。"
    elif level == "camera_metadata":
        summary = "仅检测到相机/曝光 EXIF 等弱来源线索，未发现 AI 标记。"
    else:
        summary = "未发现可用的 AI 或相机来源标记；元数据中性。"
    if verified_c2pa_ai:
        if level != "ai_provenance":
            summary += " C2PA 内容凭证也声明 AI/算法生成（已通过密码学验证）。"
    elif native_manifest and c2pa_valid:
        summary += " 检测到有效 C2PA 内容凭证，但未声明 AI/算法生成。"
    elif native_manifest and c2pa_valid is False:
        summary += " C2PA 清单验证失败，其中的声明不作为来源证据。"
    elif structured_markers or (not validator_available and c2pa_result.get("read_error")):
        summary += " 检测到 C2PA/JUMBF 标记，但未能验证为有效清单。"
    elif c2pa_result.get("read_error"):
        summary += " C2PA 读取器未能解析清单。"
    elif container.get("inspected"):
        summary += " 未发现结构化 C2PA/JUMBF 标记。"
    c2pa_marker_present = bool(native_manifest or structured_markers)
    container_note = (
        "容器结构检查：PNG caBX、JPEG APP11 JUMBF、WebP C2PA；忽略 IDAT/扫描数据等像素压缩字节。"
    )
    validator_note = str(c2pa_result.get("note") or "")
    c2pa_info = {
        **container,
        **{key: value for key, value in c2pa_result.items() if key != "note"},
        "marker_present": c2pa_marker_present,
        "structural_marker_present": bool(structured_markers),
        "container_inspected": bool(container.get("inspected")),
        "structured_markers": structured_markers,
        "trained_algorithmic_media_found": ai_source_type_hit,
        "note": (validator_note + " " + container_note).strip(),
    }
    return {
        "summary": summary,
        "evidence": evidence,
        "signals": signals,
        "fields": {
            "exif": fields,
            "xmp": xmp_fields,
            "text_chunks": png_text,
            "comment": comment,
            "c2pa": c2pa_info,
        },
        "notes": [
            "不把元数据缺失或相机 EXIF 当作非 AI 的证明。",
            "C2PA 使用官方 c2pa-python 在本地读取并验证（关闭远程清单抓取）；Valid 表示签名/哈希有效但签名者未受信任，Trusted 还需信任锚通过。Invalid 清单的 AI 声明不计入来源证据；C2PA 声明本身也不等于独立事实。",
        ],
    }


def run_metadata_engine(info: Any, settings: dict | None = None) -> dict:
    metadata = inspect_metadata(info)
    evidence = metadata["evidence"]
    return {
        "ai_probability": evidence["ai_probability"],
        "score_type": "metadata_evidence_rule",
        "summary": metadata["summary"],
        "source": "文件内嵌元数据规则（EXIF / XMP / 文本块 / 本地 C2PA 验证）",
        "details": metadata,
        "_engine_meta": dict(ENGINE_BY_ID["metadata"]),
    }
