"""Defaults, engine catalogue, presets and optional local configuration."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

from . import __version__
from .errors import ConfigError

APP_ROOT = Path(__file__).resolve().parent.parent
APP_NAME = "AIDetector"
VERSION = __version__

DEFAULT_CONFIG: dict[str, Any] = {
    "network": {
        "proxy": "auto",
        "connect_timeout_s": 8,
    },
    # Three role-based, endpoint-agnostic OpenAI-compatible chat slots. Each
    # slot has its own base_url / model / credential reference; no provider or
    # product name is hard-coded in the application.
    "vision_models": {
        "screening": {
            "label": "",
            "base_url": "",
            "model": "",
            "api_key": "",
            "api_key_env": "AIDETECTOR_SCREENING_API_KEY",
            "api_key_file": "",
            "timeout_s": 150,
            "max_tokens": 3000,
        },
        "light": {
            "label": "",
            "base_url": "",
            "model": "",
            "api_key": "",
            "api_key_env": "AIDETECTOR_LIGHT_API_KEY",
            "api_key_file": "",
            "timeout_s": 200,
            "max_tokens": 900,
        },
        "flagship": {
            "label": "",
            "base_url": "",
            "model": "",
            "api_key": "",
            "api_key_env": "AIDETECTOR_FLAGSHIP_API_KEY",
            "api_key_file": "",
            "timeout_s": 200,
            "max_tokens": 900,
        },
    },
    "models": {
        "smogy": {
            "dir": "models/smogy",
            "file": "model.onnx",
            "onnx_threads": 4,
        },
        "community_forensics": {
            "dir": "models/community_forensics",
            "file": "model.onnx",
            "onnx_threads": 4,
        },
    },
    "online": {
        "wasitai_timeout_s": 55,
        "illuminarty_timeout_s": 65,
        "isgenai_timeout_s": 70,
        "hf_space_timeout_s": 100,
        "isgenai_max_retries": 1,
    },
    "vlm": {
        "max_side": 896,
        "jpeg_quality": 85,
    },
    "reports_dir": "reports",
}

ENGINE_CATALOG: tuple[dict[str, str], ...] = (
    {"id": "metadata", "name": "来源元数据", "category": "provenance", "group": "provenance_metadata", "short": "EXIF · XMP · C2PA 标记"},
    {"id": "smogy", "name": "SMOGY Swin", "category": "local_model", "group": "forensic_models", "short": "本地 ONNX · 224px"},
    {"id": "community_forensics", "name": "Community Forensics 2026", "category": "local_model", "group": "forensic_models", "short": "本地 ONNX · 低清鲁棒"},
    {"id": "wasitai", "name": "WasItAI · Horus-V", "category": "online_detector", "group": "online_detectors", "short": "在线检测器"},
    {"id": "illuminarty", "name": "Illuminarty", "category": "online_detector", "group": "online_detectors", "short": "在线检测器"},
    {"id": "isgenai", "name": "isGenAI · Sightengine", "category": "online_detector", "group": "online_detectors", "short": "无密钥 API · 证据聚合"},
    {"id": "hf_hussein", "name": "HF Space · Hussein", "category": "online_detector", "group": "online_detectors", "short": "社区在线 · CLIP 校准检测"},
    {"id": "hf_wiltodelta", "name": "HF Space · RAIW", "category": "online_detector", "group": "online_detectors", "short": "社区在线 · 生成器归因"},
    {"id": "hf_arkiit", "name": "HF Space · SDXL Detector", "category": "online_detector", "group": "online_detectors", "short": "社区在线 · Organika SDXL"},
    {"id": "screening", "name": "视觉初筛模型", "category": "vision_model", "group": "vision_models", "short": "初筛 · 快速保守"},
    {"id": "light", "name": "轻量视觉模型", "category": "vision_model", "group": "vision_models", "short": "均衡模式 · 轻量快筛"},
    {"id": "flagship", "name": "旗舰精查模型", "category": "vision_model", "group": "vision_models", "short": "深度模式 · 精细排查"},
)
ENGINE_BY_ID = {item["id"]: item for item in ENGINE_CATALOG}
ENGINE_ORDER = [item["id"] for item in ENGINE_CATALOG]

PRESETS: dict[str, list[str]] = {
    "offline": ["metadata", "smogy", "community_forensics"],
    "balanced": [
        "metadata", "smogy", "community_forensics", "wasitai", "illuminarty", "isgenai",
        "hf_hussein", "hf_wiltodelta", "hf_arkiit", "screening", "light",
    ],
    "deep": [
        "metadata", "smogy", "community_forensics", "wasitai", "illuminarty", "isgenai",
        "hf_hussein", "hf_wiltodelta", "hf_arkiit", "screening", "light", "flagship",
    ],
}
PRESET_LABELS = {"offline": "离线", "balanced": "均衡", "deep": "深度"}

OFFLINE_ENGINE_IDS = ("metadata", "smogy", "community_forensics")
LOCAL_ENGINE_IDS = set(OFFLINE_ENGINE_IDS)
ONLINE_DETECTOR_IDS = ("wasitai", "illuminarty", "isgenai", "hf_hussein", "hf_wiltodelta", "hf_arkiit")
VISION_SLOT_IDS = ("screening", "light", "flagship")
VISION_SLOT_LABELS = {"screening": "初筛模型", "light": "轻量视觉模型", "flagship": "旗舰精查模型"}
VISION_ENGINE_IDS = VISION_SLOT_IDS
REMOTE_ENGINE_IDS = set(ONLINE_DETECTOR_IDS) | set(VISION_ENGINE_IDS)

GROUP_LABELS = {
    "forensic_models": "本地模型",
    "online_detectors": "在线检测器",
    "vision_models": "视觉大模型",
    "provenance_metadata": "来源元数据",
}
GROUP_BASE_WEIGHTS = {
    "forensic_models": 0.40,
    "online_detectors": 0.20,
    "vision_models": 0.30,
    "provenance_metadata": 0.10,
}
GROUP_ORDER = ["forensic_models", "online_detectors", "vision_models", "provenance_metadata"]

CATEGORY_LABELS = {
    "provenance": "元数据",
    "local_model": "本地模型",
    "online_detector": "在线检测器",
    "vision_model": "视觉模型",
}


def _deep_merge(base: dict, updates: dict) -> dict:
    for key, value in updates.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = value
    return base


def load_settings(config_path: str | os.PathLike | None = None) -> dict[str, Any]:
    """Load the role-slot config, falling back to the public example config.

    The returned dict carries private path metadata prefixed with ``_``; it is
    never written to a report. API keys are not part of this object.
    """
    env_path = os.environ.get("AIDETECTOR_CONFIG")
    settings = copy.deepcopy(DEFAULT_CONFIG)
    explicit = config_path or env_path
    chosen: Path | None = None
    source = "builtin_defaults"
    if explicit:
        chosen = Path(explicit)
        if not chosen.exists():
            raise ConfigError("config_not_found", f"找不到指定的配置文件：{chosen}")
        source = "explicit"
    elif (APP_ROOT / "config.json").exists():
        chosen = APP_ROOT / "config.json"
        source = "local_config"
    elif (APP_ROOT / "config.example.json").exists():
        # A working, secret-free example is also the zero-config fallback so
        # the project runs out of the box; it is never written or auto-edited.
        chosen = APP_ROOT / "config.example.json"
        source = "example_fallback"
    loaded_from = None
    if chosen is not None and chosen.exists():
        try:
            loaded = json.loads(chosen.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            raise ConfigError("bad_config", f"配置文件无法解析：{chosen}", detail=str(exc)) from exc
        if not isinstance(loaded, dict):
            raise ConfigError("bad_config", f"配置文件顶层应为对象：{chosen}")
        unknown_keys = sorted(set(loaded) - set(DEFAULT_CONFIG))
        if unknown_keys:
            raise ConfigError(
                "unknown_config_key",
                f"配置包含未知顶层键：{', '.join(unknown_keys)}。当前格式使用 vision_models.{{screening,light,flagship}}；请从 config.example.json 配置示例开始。",
            )
        _deep_merge(settings, loaded)
        loaded_from = chosen.resolve()
    settings["_config_path"] = str(loaded_from) if loaded_from else ""
    settings["_config_dir"] = str(loaded_from.parent if loaded_from else APP_ROOT)
    settings["_config_source"] = source
    return settings


def project_path(settings: dict, value: str | os.PathLike) -> Path:
    """Resolve a model/report path, relative to the project by default."""
    candidate = Path(value)
    if candidate.is_absolute():
        return candidate
    return APP_ROOT / candidate


def key_file_path(settings: dict, value: str | None) -> Path | None:
    if not value:
        return None
    candidate = Path(value)
    if candidate.is_absolute():
        return candidate
    config_dir = Path(settings.get("_config_dir") or APP_ROOT)
    beside_config = config_dir / candidate
    if beside_config.exists():
        return beside_config
    return APP_ROOT / candidate


def read_api_key(settings: dict, slot: str) -> str | None:
    """Read one role slot's key from env, literal config, or its own file.

    Precedence: ``api_key_env`` environment variable → literal ``api_key`` →
    ``api_key_file``. Each slot has independent references. Never log the
    return value or include it in a report.
    """
    cfg = settings.get("vision_models", {}).get(slot, {})
    env_name = cfg.get("api_key_env")
    if env_name:
        value = os.environ.get(env_name, "").strip()
        if value:
            return value
    literal = cfg.get("api_key")
    if isinstance(literal, str) and literal.strip():
        return literal.strip()
    file_path = key_file_path(settings, cfg.get("api_key_file"))
    if file_path and file_path.exists():
        try:
            value = file_path.read_text(encoding="utf-8-sig").strip()
            return value or None
        except OSError:
            return None
    return None


def api_key_source(settings: dict, slot: str) -> str | None:
    """Describe where a slot's credential comes from without revealing it."""
    cfg = settings.get("vision_models", {}).get(slot, {})
    env_name = cfg.get("api_key_env")
    if env_name and os.environ.get(env_name, "").strip():
        return f"环境变量 {env_name}"
    literal = cfg.get("api_key")
    if isinstance(literal, str) and literal.strip():
        return "配置项 api_key"
    file_path = key_file_path(settings, cfg.get("api_key_file"))
    if file_path and file_path.exists():
        try:
            if file_path.read_text(encoding="utf-8-sig").strip():
                return str(file_path)
        except OSError:
            return None
    return None


def engine_metadata(engine_id: str, settings: dict | None = None) -> dict:
    """Return catalogue metadata, using the configured label for vision slots."""
    meta = dict(ENGINE_BY_ID[engine_id])
    if settings and engine_id in VISION_SLOT_IDS:
        cfg = settings.get("vision_models", {}).get(engine_id, {})
        label = str(cfg.get("label") or "").strip()
        model = str(cfg.get("model") or "").strip()
        if label:
            meta["name"] = label
        elif model:
            meta["name"] = f"{meta['name']} · {model}"
        if model:
            meta["configured_model"] = model
    return meta


def engine_requested(engine_id: str, settings: dict | None = None) -> dict[str, str]:
    return engine_metadata(engine_id, settings)
