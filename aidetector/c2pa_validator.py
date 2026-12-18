"""Read and validate embedded C2PA Content Credentials with the official CAI SDK.

The downstream metadata layer combines this native result with container-aware
structure inspection. C2PA claims are only allowed to influence evidence when
the native validator reports a cryptographically valid manifest (state Valid
or Trusted); an Invalid/tampered manifest is shown as a warning, not as proof.

Local-only guarantee: a Context is created with ``verify.remote_manifest_fetch``
disabled, so validating a file never fetches a remote manifest or OCSP data.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

AI_SOURCE_MARKERS = ("trainedalgorithmicmedia", "compositewithtrainedalgorithmicmedia", "algorithmicmedia")
ACTION_LABELS = {
    "c2pa.created": "创建",
    "c2pa.opened": "打开已有文件",
    "c2pa.edited": "编辑",
    "c2pa.color_adjustments": "调色",
    "c2pa.cropped": "裁剪",
    "c2pa.resized": "缩放",
    "c2pa.filtered": "加滤镜",
    "c2pa.placed": "置入素材",
    "c2pa.published": "发布",
    "c2pa.converted": "格式转换",
    "c2pa.produced": "制作",
    "c2pa.republished": "重新发布",
    "c2pa.translated": "翻译",
}


def _short(value: Any, limit: int = 500) -> str:
    text = " ".join(str(value or "").split())
    return text[:limit]


def action_label(action: Any) -> str:
    text = str(action or "")
    return str(ACTION_LABELS.get(text, text.replace("c2pa.", "") or "未知动作"))


def c2pa_display_lines(c2pa: Any) -> list[str]:
    """Human-readable lines for GUI/CLI cards (not HTML-escaped)."""
    if not isinstance(c2pa, dict) or not c2pa.get("manifest_present"):
        return []
    manifest = c2pa.get("active_manifest") if isinstance(c2pa.get("active_manifest"), dict) else {}
    state = c2pa.get("validation_state") or "未知"
    trust = c2pa.get("signer_trust") or "unknown"
    lines = [
        f"C2PA 内容凭证：{state} · 签名者信任 {trust} · {len(c2pa.get('manifests') or [])} 份清单"
    ]
    title = manifest.get("title")
    generator = manifest.get("claim_generator")
    if title or generator:
        lines.append(f"清单：{title or '未命名'}" + (f" · {generator}" if generator else ""))
    actions = manifest.get("actions") or []
    if actions:
        pieces = []
        for item in actions[:6]:
            piece = action_label(item.get("action"))
            if item.get("software_agent"):
                piece += f"（{item['software_agent']}）"
            pieces.append(piece)
        lines.append("动作链：" + " → ".join(pieces) + (" → …" if len(actions) > 6 else ""))
    source_types = manifest.get("digital_source_types") or []
    if source_types:
        compact = [s.rstrip("/").rsplit("/", 1)[-1] or s for s in source_types[:5]]
        lines.append("数字源类型：" + "、".join(compact) + ("…" if len(source_types) > 5 else ""))
    authors = manifest.get("authors") or []
    if authors:
        lines.append("作者声明：" + "、".join(str(x) for x in authors[:4]))
    ingredients = manifest.get("ingredients") or []
    if ingredients:
        bits = ["/".join(str(x) for x in (item.get("title"), item.get("relationship")) if x) for item in ingredients[:4]]
        lines.append("素材链：" + "；".join(bits) + ("…" if len(ingredients) > 4 else ""))
    failures = c2pa.get("failure_codes") or []
    if failures:
        lines.append("验证信息：" + "、".join(str(x) for x in failures[:5]))
    return lines


def _agent_text(value: Any) -> str:
    if isinstance(value, dict):
        name = value.get("name") or value.get("Name") or ""
        version = value.get("version") or value.get("Version") or ""
        return _short(" ".join(str(part) for part in (name, version) if part), 220)
    if isinstance(value, list):
        return "; ".join(_agent_text(item) for item in value[:4] if _agent_text(item))[:300]
    return _short(value, 220)


def _collect_source_types(value: Any, output: list[str], depth: int = 0) -> None:
    if depth > 8 or len(output) >= 80:
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() == "digitalsourcetype":
                if isinstance(item, str):
                    output.append(item)
                elif isinstance(item, list):
                    output.extend(str(x) for x in item if isinstance(x, str))
            else:
                _collect_source_types(item, output, depth + 1)
    elif isinstance(value, list):
        for item in value[:100]:
            _collect_source_types(item, output, depth + 1)


def _normalise_messages(items: Any, limit: int = 30) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    if not isinstance(items, list):
        return result
    for item in items[:limit]:
        if isinstance(item, dict):
            result.append({
                "code": _short(item.get("code") or item.get("status"), 120),
                "explanation": _short(item.get("explanation") or item.get("message"), 420),
                "url": _short(item.get("url"), 360),
            })
        elif item:
            result.append({"code": "", "explanation": _short(item, 420), "url": ""})
    return result


def _summarise_manifest(label: str, manifest: dict, active: bool) -> dict[str, Any]:
    assertions = manifest.get("assertions") if isinstance(manifest.get("assertions"), list) else []
    actions: list[dict[str, Any]] = []
    source_types: list[str] = []
    assertion_labels: list[str] = []
    authors: list[str] = []
    for assertion in assertions:
        if not isinstance(assertion, dict):
            continue
        assertion_label = str(assertion.get("label") or "")
        if assertion_label:
            assertion_labels.append(assertion_label)
        data = assertion.get("data")
        _collect_source_types(data, source_types)
        if assertion_label.startswith("c2pa.actions"):
            raw_actions = data.get("actions") if isinstance(data, dict) else data
            if isinstance(raw_actions, list):
                for action in raw_actions[:40]:
                    if not isinstance(action, dict):
                        continue
                    actions.append({
                        "action": _short(action.get("action"), 120),
                        "software_agent": _agent_text(action.get("softwareAgent")),
                        "digital_source_type": _short(action.get("digitalSourceType"), 260),
                    })
        if assertion_label.startswith("stds.schema-org.CreativeWork") and isinstance(data, dict):
            raw_authors = data.get("author")
            if isinstance(raw_authors, list):
                for author in raw_authors[:10]:
                    if isinstance(author, dict) and author.get("name"):
                        authors.append(_short(author.get("name"), 160))
                    elif isinstance(author, str):
                        authors.append(_short(author, 160))
    # Preserve order while removing duplicates.
    unique_types = list(dict.fromkeys(item for item in source_types if item))
    matched_ai = [
        item for item in unique_types
        if any(marker in item.lower() for marker in AI_SOURCE_MARKERS)
    ]
    generator_info = manifest.get("claim_generator_info")
    if isinstance(generator_info, list):
        generator_info = [
            {"name": _short(item.get("name"), 140), "version": _short(item.get("version"), 80)} if isinstance(item, dict) else _short(item, 160)
            for item in generator_info[:10]
        ]
    else:
        generator_info = []
    signature = manifest.get("signature_info") if isinstance(manifest.get("signature_info"), dict) else {}
    ingredients = []
    if isinstance(manifest.get("ingredients"), list):
        for item in manifest["ingredients"][:20]:
            if isinstance(item, dict):
                ingredients.append({
                    "title": _short(item.get("title") or item.get("dc:title"), 220),
                    "format": _short(item.get("format") or item.get("dc:format"), 100),
                    "relationship": _short(item.get("relationship"), 80),
                })
    return {
        "label": _short(label, 220),
        "title": _short(manifest.get("title"), 220),
        "format": _short(manifest.get("format"), 100),
        "claim_generator": _short(manifest.get("claim_generator"), 260),
        "claim_generator_info": generator_info,
        "instance_id": _short(manifest.get("instance_id"), 220),
        "signature_info": {
            "alg": _short(signature.get("alg"), 40),
            "common_name": _short(signature.get("common_name"), 160),
            "issuer": _short(signature.get("issuer"), 220),
            "time": _short(signature.get("time"), 80),
            "cert_serial_number": _short(signature.get("cert_serial_number"), 120),
        },
        "actions": actions[:30],
        "digital_source_types": unique_types[:30],
        "matched_ai_source_types": matched_ai[:12],
        "ai_generated_declared": bool(matched_ai),
        "ingredients": ingredients,
        "authors": authors[:10],
        "assertion_labels": list(dict.fromkeys(assertion_labels))[:30],
        "assertion_count": len(assertions),
        "is_active": bool(active),
    }


def inspect_c2pa(path: str | Path) -> dict[str, Any]:
    """Return a compact, JSON-safe C2PA summary for one image path.

    ``manifest_present``/``validation_state`` come from the official native
    reader. ``cryptographically_valid`` includes state Valid or Trusted;
    ``signer_trusted`` is true only for Trusted. A cryptographically valid
    manifest with an untrusted signer is deliberately NOT reported as trusted.
    """
    result: dict[str, Any] = {
        "validator": {
            "name": "c2pa-python",
            "version": None,
            "sdk_version": None,
            "available": False,
            "mode": "local_native",
            "remote_manifest_fetch": False,
        },
        "manifest_present": False,
        "validation_state": None,
        "cryptographically_valid": None,
        "signer_trusted": None,
        "signer_trust": "unknown",
        "validation_status": [],
        "failure_codes": [],
        "success_codes": [],
        "informational_codes": [],
        "active_manifest_label": None,
        "active_manifest": None,
        "manifests": [],
        "ai_generated_declared": False,
        "verified_ai_declaration": False,
        "embedded": None,
        "read_error": None,
        "note": "",
    }
    try:
        import c2pa  # type: ignore
    except Exception as exc:
        result["note"] = f"本地 C2PA 验证器不可用：{type(exc).__name__}"
        result["read_error"] = {"type": type(exc).__name__, "message": _short(exc, 220)}
        return result
    result["validator"].update({
        "available": True,
        "version": getattr(c2pa, "__version__", None),
        "sdk_version": c2pa.sdk_version(),
    })
    try:
        # Explicit offline reading: never let validation fetch a remote manifest.
        settings = c2pa.Settings.from_dict({"verify": {"remote_manifest_fetch": False}})
        with c2pa.Context(settings) as context:
            with c2pa.Reader(str(path), context=context) as reader:
                state = str(reader.get_validation_state() or "")
                data = json.loads(reader.json())
                try:
                    embedded = reader.is_embedded()
                    embedded = bool(embedded() if callable(embedded) else embedded)
                except Exception:
                    embedded = None
    except Exception as exc:
        class_name = type(exc).__name__
        message = str(exc)
        if "ManifestNotFound" in class_name or "ManifestNotFound" in message or "no JUMBF data found" in message:
            result["note"] = "未发现可读取的内嵌 C2PA 清单。"
            return result
        result["note"] = "C2PA 验证器未能读取或解析该文件的清单。"
        result["read_error"] = {"type": class_name, "message": _short(message, 320)}
        return result
    if not isinstance(data, dict):
        result["note"] = "C2PA 验证器返回了非对象结果。"
        result["read_error"] = {"type": "BadReaderOutput", "message": "manifest store is not an object"}
        return result

    state_upper = state.strip()
    state_key = state_upper.lower()
    crypto_valid = state_key in {"valid", "trusted"}
    signer_trusted = state_key == "trusted"
    validation_results = data.get("validation_results") if isinstance(data.get("validation_results"), dict) else {}
    active_results = validation_results.get("activeManifest") if isinstance(validation_results.get("activeManifest"), dict) else {}
    failure = _normalise_messages(active_results.get("failure"))
    success = _normalise_messages(active_results.get("success"))
    informational = _normalise_messages(active_results.get("informational"))
    validation_status = _normalise_messages(data.get("validation_status"))
    if not validation_status and failure:
        validation_status = list(failure)
    manifests_raw = data.get("manifests") if isinstance(data.get("manifests"), dict) else {}
    active_label = str(data.get("active_manifest") or "")
    summaries = [
        _summarise_manifest(str(label), manifest, str(label) == active_label)
        for label, manifest in manifests_raw.items() if isinstance(manifest, dict)
    ]
    active_summary = next((item for item in summaries if item["is_active"]), summaries[0] if summaries else None)
    ai_declared = bool(active_summary and active_summary["ai_generated_declared"])
    result.update({
        "manifest_present": bool(summaries),
        "validation_state": state_upper or None,
        "cryptographically_valid": crypto_valid,
        "signer_trusted": signer_trusted if crypto_valid else None,
        "signer_trust": "trusted" if signer_trusted else "untrusted" if crypto_valid else "unknown",
        "validation_status": validation_status,
        "failure_codes": [item["code"] for item in failure if item["code"]],
        "success_codes": [item["code"] for item in success if item["code"]],
        "informational_codes": [item["code"] for item in informational if item["code"]],
        "active_manifest_label": active_label or None,
        "active_manifest": active_summary,
        "manifests": summaries,
        "ai_generated_declared": ai_declared,
        "verified_ai_declaration": bool(ai_declared and crypto_valid),
        "embedded": embedded,
    })
    if not crypto_valid:
        result["note"] = "C2PA 清单存在，但 validation_state 不是 Valid/Trusted；不应信任其中的声明。"
    elif signer_trusted:
        result["note"] = "C2PA 清单验证为 Trusted：密码学签名、数据哈希与签名者信任均通过。"
    else:
        result["note"] = "C2PA 清单验证状态为 Valid：密码学签名与数据哈希有效；签名者身份未达到 Trusted（见 validation_status）。"
    return result
