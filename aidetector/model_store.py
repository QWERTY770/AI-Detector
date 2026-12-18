"""Verify and, if needed, restore the bundled local model files."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Callable

import requests

from .config import APP_ROOT, project_path
from .errors import ConfigError, EngineError
from .net import build_session, short_error_text

MANIFEST_PATH = APP_ROOT / "models" / "MANIFEST.json"


def load_manifest() -> dict:
    try:
        return json.loads(MANIFEST_PATH.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        raise ConfigError("missing_manifest", f"无法读取模型清单：{MANIFEST_PATH.name}", detail=str(exc)) from exc


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def verify_models(settings: dict, verify_hashes: bool = True) -> list[dict]:
    manifest = load_manifest()
    checks: list[dict] = []
    for model_id, model in manifest.get("models", {}).items():
        for file_entry in model.get("files", []):
            path = project_path(settings, file_entry["path"])
            check = {
                "model_id": model_id,
                "model_name": model.get("name", model_id),
                "file": file_entry["path"],
                "path": str(path),
                "exists": path.exists(),
                "expected_sha256": file_entry.get("sha256"),
                "actual_sha256": None,
                "hash_ok": None,
                "required": bool(file_entry.get("required", False)),
            }
            if path.exists() and verify_hashes and file_entry.get("sha256"):
                check["actual_sha256"] = sha256_file(path)
                check["hash_ok"] = check["actual_sha256"].lower() == file_entry["sha256"].lower()
            elif path.exists():
                check["hash_ok"] = True
            checks.append(check)
    return checks


def download_models(
    settings: dict,
    *,
    force: bool = False,
    proxy_override: str | None = None,
    log: Callable[[str], None] = print,
) -> list[str]:
    """Download missing/corrupt files from pinned Hugging Face revisions; returns errors."""
    manifest = load_manifest()
    errors: list[str] = []
    session, _ = build_session(settings, proxy_override)
    try:
        for model_id, model in manifest.get("models", {}).items():
            for file_entry in model.get("files", []):
                if not file_entry.get("download_url"):
                    continue
                target = project_path(settings, file_entry["path"])
                target.parent.mkdir(parents=True, exist_ok=True)
                expected = file_entry.get("sha256", "").lower()
                if target.exists() and not force:
                    size_ok = not file_entry.get("size") or target.stat().st_size == file_entry["size"]
                    if size_ok and (not expected or sha256_file(target).lower() == expected):
                        log(f"[跳过] {file_entry['path']} 已存在且校验通过")
                        continue
                log(f"[下载] {file_entry['path']} …")
                temp = target.with_name(target.name + ".part")
                try:
                    with session.get(file_entry["download_url"], stream=True, timeout=(15, 180)) as response:
                        response.raise_for_status()
                        digest = hashlib.sha256()
                        with temp.open("wb") as handle:
                            for chunk in response.iter_content(1024 * 1024):
                                if chunk:
                                    handle.write(chunk)
                                    digest.update(chunk)
                    actual = digest.hexdigest().lower()
                    if expected and actual != expected:
                        temp.unlink(missing_ok=True)
                        errors.append(f"{file_entry['path']}: SHA-256 校验失败")
                        log(f"[失败] {file_entry['path']} SHA-256 不匹配")
                        continue
                    temp.replace(target)
                    log(f"[完成] {file_entry['path']} ({target.stat().st_size / 1048576:.1f} MiB)")
                except (requests.RequestException, OSError) as exc:
                    temp.unlink(missing_ok=True)
                    errors.append(f"{file_entry['path']}: {type(exc).__name__}: {short_error_text(str(exc), 140)}")
                    log(f"[失败] {file_entry['path']}：{short_error_text(str(exc), 140)}")
    finally:
        session.close()
    return errors
