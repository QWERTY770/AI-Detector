"""Public web detectors with conservative handling of their native scores."""
from __future__ import annotations

import time
from typing import Any

import requests

from ..config import ENGINE_BY_ID
from ..errors import EngineError
from ..imaging import ImageInfo, upload_file
from ..net import build_session, response_error, short_error_text

WASITAI_URL = "https://wasitai.com/"
WASITAI_CHECK_URL = "https://wasitai.com/api/images/check-is-it-ai"
ILLUMINARTY_URL = "https://app.illuminarty.ai/"
ILLUMINARTY_CHECK_URL = "https://app.illuminarty.ai/api/analysis/image"
ISGENAI_CHECK_URL = "https://isgenai.com/v1/check"
HF_HUSSEIN_HOST = "https://husseinelsaadi-ai-image-detector.hf.space"
HF_HUSSEIN_API = "predict"
HF_WILT_HOST = "https://wiltodelta-ai-image-detector.hf.space"
HF_WILT_API = "classify_image"
HF_ARKIIT_HOST = "https://arkiitkgp-ai-image-detector.hf.space"
HF_ARKIIT_API = "predict"


def parse_wasitai(payload: Any) -> tuple[float, dict]:
    """Parse WasItAI's public web response.

    WasItAI exposes a direction (isItAi) and an ordinal bucket, not a calibrated
    probability. We map that ordinal to a pseudo-probability for fusion and
    keep the original fields untouched.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("isItAi"), bool):
        raise EngineError("bad_response", "WasItAI 返回内容不含有效的 isItAi 字段。")
    is_ai = payload["isItAi"]
    block = payload.get("classificationSliderBlock")
    try:
        block = int(block)
    except (TypeError, ValueError):
        block = None
    if block == 2:
        pseudo = 0.88 if is_ai else 0.12
        bucket = "strong"
    elif block == 1:
        pseudo = 0.70 if is_ai else 0.30
        bucket = "moderate"
    elif block == 0:
        pseudo = 0.58 if is_ai else 0.42
        bucket = "weak"
    else:
        pseudo = 0.80 if is_ai else 0.20
        bucket = "unknown"
    description = short_error_text(str(payload.get("classificationDescription") or ""), 500)
    details = {
        "provider": "WasItAI",
        "raw": {
            "isItAi": is_ai,
            "classificationSliderBlock": block,
            "classificationDescription": description,
            "classifierModelUsed": payload.get("classifierModelUsed"),
            "requestId": payload.get("requestId"),
        },
        "native_model": payload.get("classifierModelUsed") or "unknown",
        "confidence_bucket": bucket,
        "score_type": "vendor_ordinal_mapped",
        "mapping_note": "厂商只返回分类和有序置信档位；用于融合的伪概率由本工具按档位启发式映射",
        "pseudo_probability": pseudo,
    }
    return pseudo, details


def parse_illuminarty(payload: Any) -> tuple[float, dict]:
    if not isinstance(payload, dict):
        raise EngineError("bad_response", "Illuminarty 返回内容不是 JSON 对象。")
    data = payload.get("data")
    if not isinstance(data, dict) or "probability" not in data:
        raise EngineError("bad_response", "Illuminarty 返回内容不含 probability 字段。")
    if isinstance(data["probability"], bool):
        raise EngineError("bad_response", "Illuminarty 的 probability 是布尔值而非概率数字。")
    try:
        probability = float(data["probability"])
    except (TypeError, ValueError) as exc:
        raise EngineError("bad_response", "Illuminarty 的 probability 不是数字。") from exc
    if not 0.0 <= probability <= 1.0:
        raise EngineError("bad_response", "Illuminarty 的 probability 超出 0–1 范围，无法可靠解释。")
    return probability, {
        "provider": "Illuminarty",
        "raw": {"status": payload.get("status"), "probability": probability, "details": data.get("details", {})},
        "score_type": "vendor_numeric_probability",
        "note": "网页端免费检测仅返回概率；模型识别、区域定位等付费字段可能为空。",
    }


def _number_in_unit_interval(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if 0.0 <= number <= 1.0 else None


def parse_isgenai(payload: Any) -> tuple[float | None, dict]:
    """Parse isGenAI's documented keyless check response.

    The aggregator may run several adapters. We only fuse its numeric
    ``probabilistic_detector`` evidence (observed provider: Sightengine); a
    provenance/disclosure-only result is valid but does not become a numeric
    detector probability.
    """
    if not isinstance(payload, dict) or payload.get("schema") != "isgenai.check.v1":
        raise EngineError("bad_response", "isGenAI 返回内容缺少 isgenai.check.v1 标识。")
    evidence = payload.get("evidence") if isinstance(payload.get("evidence"), list) else []
    numeric: list[float] = []
    numeric_evidence: list[dict] = []
    for item in evidence:
        if not isinstance(item, dict):
            continue
        if item.get("class") != "probabilistic_detector":
            continue
        details = item.get("details") if isinstance(item.get("details"), dict) else {}
        score = _number_in_unit_interval(details.get("score"))
        if score is None:
            continue
        numeric.append(score)
        numeric_evidence.append({
            "provider": item.get("provider"),
            "mechanism": item.get("mechanism"),
            "outcome": item.get("outcome"),
            "strength": item.get("strength"),
            "directness": item.get("directness"),
            "score": score,
            "summary": short_error_text(str(item.get("summary") or ""), 300),
        })
    probability = (sum(numeric) / len(numeric)) if numeric else None
    verdict = payload.get("verdict") if isinstance(payload.get("verdict"), dict) else {}
    public_result = payload.get("public_result") if isinstance(payload.get("public_result"), dict) else {}
    input_info = payload.get("input") if isinstance(payload.get("input"), dict) else {}
    adapter_summary = []
    for run in payload.get("adapter_runs", []) if isinstance(payload.get("adapter_runs"), list) else []:
        if isinstance(run, dict) and run.get("status") in {"available", "rate_limited", "unavailable", "error", "access_required"}:
            adapter_summary.append({
                "adapter": run.get("adapter"),
                "status": run.get("status"),
                "outcome": run.get("outcome"),
                "duration_ms": run.get("duration_ms"),
            })
    details = {
        "provider": "isGenAI",
        "upstream_probabilistic_detectors": sorted({str(item.get("provider")) for item in numeric_evidence}),
        "numeric_evidence": numeric_evidence,
        "raw_verdict": {
            "code": verdict.get("code"), "label": verdict.get("label"),
            "summary": short_error_text(str(verdict.get("summary") or ""), 420),
            "confidence": verdict.get("confidence"),
        },
        "public_result": {
            "headline": public_result.get("headline"), "basis": public_result.get("basis"),
            "summary": short_error_text(str(public_result.get("summary") or ""), 500),
            "caveat": short_error_text(str(public_result.get("caveat") or ""), 500),
        },
        "adapter_summary": adapter_summary[:16],
        "check_id": payload.get("id"),
        "privacy_requested": "private",
        "privacy_returned": input_info.get("privacy"),
        "score_type": "isgenai_probabilistic_detector_mean",
        "note": "isGenAI private 表示不公开结果记录，并不代表只在本地处理；上传仍会发送到其服务端及配置的检测适配器。",
    }
    return probability, details


def isgenai_scan_failed(details: dict) -> bool:
    """HTTP 200 does not guarantee a completed scan; upstream 'SCAN FAILED' is an error."""
    public = details.get("public_result") if isinstance(details.get("public_result"), dict) else {}
    return str(public.get("headline") or "").strip().upper() == "SCAN FAILED" or str(public.get("basis") or "").strip().lower() == "unavailable"


def parse_hf_hussein_payload(data: Any) -> tuple[float, dict]:
    """Parse the label output of the Hussein Elsaadi Gradio Space."""
    if not isinstance(data, list):
        raise EngineError("bad_response", "HF Space · Hussein 返回的不是 Gradio 结果数组。")
    probability: float | None = None
    chosen_label: str | None = None
    for item in data:
        if not isinstance(item, dict):
            continue
        value = item.get("value")
        if not isinstance(value, dict):
            continue
        confidences = value.get("confidences")
        if not isinstance(confidences, list):
            continue
        for entry in confidences:
            if not isinstance(entry, dict):
                continue
            label = str(entry.get("label") or "")
            if "ai" in label.lower():
                candidate = _number_in_unit_interval(entry.get("confidence"))
                if candidate is not None:
                    probability = candidate
                    chosen_label = label
                    break
        if probability is not None:
            break
    notes = [item for item in data if isinstance(item, str)]
    markdown = next((item for item in notes if "Probability of AI generation" in item or "Decision threshold" in item), "")
    if probability is None:
        # Defensive fallback for a rendered-only response.
        rendered = next((item for item in notes if "probability of ai generation" in item.lower()), "")
        import re

        match = re.search(r"probability of AI generation\s*([0-9.]+)\s*%", rendered, re.I)
        if match:
            probability = min(1.0, max(0.0, float(match.group(1)) / 100.0))
            chosen_label = "AI-generated"
    if probability is None:
        raise EngineError("bad_response", "HF Space · Hussein 的返回中找不到 AI 置信度字段。")
    details = {
        "provider": "Hugging Face Space · Hussein Elsaadi AI Image Detector",
        "space_url": "https://huggingface.co/spaces/husseinelsaadi/ai-image-detector",
        "model_note": "作者称 CLIP 系模型，训练覆盖 1100+ 生成器并做了温度校准；仍对未见生成器有漏检。",
        "license": "CC-BY-NC-4.0（模型/实例许可）",
        "native_label": chosen_label,
        "calibration_notes": short_error_text(markdown.replace("\n", " "), 800),
        "score_type": "space_reported_calibrated_probability",
    }
    return probability, details


def parse_hf_wiltodelta_payload(data: Any) -> tuple[float, dict]:
    """Parse the RAIW source-classifier Space's structured JSON output."""
    if not isinstance(data, list):
        raise EngineError("bad_response", "HF Space · RAIW 返回的不是 Gradio 结果数组。")
    structured = next((item for item in data if isinstance(item, dict) and "synthetic_probability" in item), None)
    if structured is None:
        raise EngineError("bad_response", "HF Space · RAIW 的返回中找不到 synthetic_probability。")
    probability = _number_in_unit_interval(structured.get("synthetic_probability"))
    if probability is None:
        raise EngineError("bad_response", "HF Space · RAIW 的 synthetic_probability 缺失或超出 0–1。")
    details = {
        "provider": "Hugging Face Space · RAIW Source Classify",
        "space_url": "https://huggingface.co/spaces/wiltodelta/ai-image-detector",
        "model_revision": structured.get("model_revision"),
        "predicted_family": structured.get("label"),
        "fine_subfamily": structured.get("fine_subfamily"),
        "version_subfamily": structured.get("version_subfamily"),
        "synthetic_detected": structured.get("synthetic_detected"),
        "reason": structured.get("reason"),
        "native_confidence": structured.get("confidence"),
        "watermark_truth": structured.get("watermark_truth"),
        "claim": short_error_text(str(structured.get("claim") or ""), 700),
        "score_type": "space_reported_synthetic_probability",
        "note": "概率为 10 类来源分类输出的 synthetic_probability；原站声明不是 SynthID/隐秘水印检测或来源证明。",
    }
    return probability, details


def parse_hf_arkiit_payload(data: Any) -> tuple[float, dict]:
    """Parse the Organika SDXL Gradio label output from the Arkiit Space."""
    if not isinstance(data, list):
        raise EngineError("bad_response", "HF Space · SDXL Detector 返回的不是 Gradio 结果数组。")
    label_block: dict | None = None
    for item in data:
        if isinstance(item, dict) and isinstance(item.get("confidences"), list):
            label_block = item
            break
        if isinstance(item, dict) and isinstance(item.get("value"), dict) and isinstance(item["value"].get("confidences"), list):
            label_block = item["value"]
            break
    if label_block is None:
        raise EngineError("bad_response", "HF Space · SDXL Detector 的返回中找不到 confidences。")
    probability: float | None = None
    chosen_label: str | None = None
    for entry in label_block.get("confidences", []):
        if not isinstance(entry, dict):
            continue
        label = str(entry.get("label") or "")
        normalized = label.strip().lower().replace("_", "-")
        if normalized in {"artificial", "ai", "ai-generated", "fake", "synthetic"} or normalized.startswith("ai-"):
            candidate = _number_in_unit_interval(entry.get("confidence"))
            if candidate is not None:
                probability = candidate
                chosen_label = label
                break
    if probability is None:
        raise EngineError("bad_response", "HF Space · SDXL Detector 的返回中找不到 AI/artificial 置信度。")
    details = {
        "provider": "Hugging Face Space · Organika SDXL Detector (Arkiit)",
        "space_url": "https://huggingface.co/spaces/arkiitkgp/ai-image-detector",
        "underlying_model": "Organika/sdxl-detector (ViT, SDXL 时代训练集)",
        "license": "Space MIT；底层 Organika/sdxl-detector 为 CC-BY-NC-3.0",
        "native_label": chosen_label,
        "score_type": "space_softmax_probability",
        "note": "较老的 Organika/sdxl-detector；与 SMOGY 同源基座，因此只给小权重，避免重复计票。",
    }
    return probability, details


def _parse_gradio_complete(payload: str) -> Any:
    import json

    try:
        return json.loads(payload)
    except Exception as exc:
        raise EngineError("bad_response", "HF Space 返回的 Gradio 结果不是合法 JSON。") from exc


def _call_gradio_space(
    session: requests.Session,
    host: str,
    api_name: str,
    payload: bytes,
    mime: str,
    *,
    connect_timeout: float,
    read_timeout: float,
    provider: str,
) -> tuple[Any, float]:
    """Call a Gradio 5 Space: upload, submit event, read SSE until complete."""
    started = time.perf_counter()
    try:
        upload = session.post(
            host + "/gradio_api/upload",
            files={"files": ("image.jpg", payload, mime)},
            timeout=(connect_timeout, min(read_timeout, 40)),
        )
        if upload.status_code != 200:
            raise _status_error(provider, upload)
        try:
            uploaded = upload.json()
        except ValueError as exc:
            raise EngineError("bad_response", f"{provider} 文件上传未返回 JSON。") from exc
        if not isinstance(uploaded, list) or not uploaded or not isinstance(uploaded[0], str):
            raise EngineError("bad_response", f"{provider} 文件上传未返回可用路径。")
        submitted = session.post(
            host + f"/gradio_api/call/{api_name}",
            json={"data": [{"path": uploaded[0], "meta": {"_type": "gradio.FileData"}}]},
            timeout=(connect_timeout, min(read_timeout, 40)),
        )
        if submitted.status_code != 200:
            raise _status_error(provider, submitted)
        try:
            event_id = submitted.json().get("event_id")
        except ValueError as exc:
            raise EngineError("bad_response", f"{provider} 未返回 Gradio event_id。") from exc
        if not event_id:
            raise EngineError("bad_response", f"{provider} 的 Gradio event_id 为空。")
        stream = session.get(
            host + f"/gradio_api/call/{api_name}/{event_id}",
            stream=True,
            timeout=(connect_timeout, read_timeout),
        )
        try:
            if stream.status_code != 200:
                raise _status_error(provider, stream)
            event_name: str | None = None
            for raw_line in stream.iter_lines(decode_unicode=True):
                if raw_line is None:
                    continue
                line = str(raw_line)
                if line.startswith("event:"):
                    event_name = line.split(":", 1)[1].strip()
                elif line.startswith("data:") and event_name in {"complete", "error"}:
                    data_line = line.split(":", 1)[1].strip()
                    if event_name == "error":
                        raise EngineError("gradio_error", f"{provider} 的在线实例返回错误。", detail=short_error_text(data_line, 260))
                    return _parse_gradio_complete(data_line), time.perf_counter() - started
            raise EngineError("online_empty_stream", f"{provider} 的 Gradio 事件流在返回 complete 前结束。")
        finally:
            stream.close()
    except requests.Timeout as exc:
        raise EngineError("online_timeout", f"{provider} 在 {read_timeout:.0f} 秒内未返回完整结果。") from exc
    except requests.RequestException as exc:
        raise EngineError("online_unreachable", f"无法连接 {provider}，请检查网络或代理。", detail=short_error_text(str(exc), 220)) from exc


def _space_result(provider: str, source: str, probability: float, details: dict, payload_bytes: int, upload_mode: str, elapsed: float) -> dict:
    details.update({"upload_mode": upload_mode, "upload_bytes": payload_bytes})
    return {
        "ai_probability": probability,
        "score_type": details["score_type"],
        "summary": "",
        "source": source,
        "details": details,
        "_network_ms": round(elapsed * 1000, 1),
    }


def run_hf_hussein(info: ImageInfo, settings: dict, proxy_override: str | None = None) -> dict:
    provider = "HF Space · Hussein"
    read_timeout = float(settings.get("online", {}).get("hf_space_timeout_s", 100))
    connect_timeout = float(settings.get("network", {}).get("connect_timeout_s", 8))
    payload, mime, upload_mode = upload_file(info)
    session, _ = build_session(settings, proxy_override)
    started = time.perf_counter()
    try:
        data, _ = _call_gradio_space(
            session, HF_HUSSEIN_HOST, HF_HUSSEIN_API, payload, mime,
            connect_timeout=connect_timeout, read_timeout=read_timeout, provider=provider,
        )
        probability, details = parse_hf_hussein_payload(data)
        result = _space_result(
            provider, "https://huggingface.co/spaces/husseinelsaadi/ai-image-detector",
            probability, details, len(payload), upload_mode, time.perf_counter() - started,
        )
        result["summary"] = (
            f"Hussein HF Space 返回 AI 概率 {probability * 100:.1f}%（CLIP 校准检测器，1100+ 生成器训练；"
            f"对未见生成器仍可能漏检）。"
        )
        return result
    finally:
        session.close()


def run_hf_wiltodelta(info: ImageInfo, settings: dict, proxy_override: str | None = None) -> dict:
    provider = "HF Space · RAIW"
    read_timeout = float(settings.get("online", {}).get("hf_space_timeout_s", 100))
    connect_timeout = float(settings.get("network", {}).get("connect_timeout_s", 8))
    payload, mime, upload_mode = upload_file(info)
    session, _ = build_session(settings, proxy_override)
    started = time.perf_counter()
    try:
        data, _ = _call_gradio_space(
            session, HF_WILT_HOST, HF_WILT_API, payload, mime,
            connect_timeout=connect_timeout, read_timeout=read_timeout, provider=provider,
        )
        probability, details = parse_hf_wiltodelta_payload(data)
        result = _space_result(
            provider, "https://huggingface.co/spaces/wiltodelta/ai-image-detector",
            probability, details, len(payload), upload_mode, time.perf_counter() - started,
        )
        family = details.get("version_subfamily") or details.get("predicted_family") or "unknown"
        result["summary"] = (
            f"RAIW 来源分类器返回 AI 概率 {probability * 100:.1f}%"
            f"（synthetic_detected={details.get('synthetic_detected')}；预测家族 {family}）。"
        )
        return result
    finally:
        session.close()


def run_hf_arkiit(info: ImageInfo, settings: dict, proxy_override: str | None = None) -> dict:
    provider = "HF Space · SDXL Detector"
    read_timeout = float(settings.get("online", {}).get("hf_space_timeout_s", 100))
    connect_timeout = float(settings.get("network", {}).get("connect_timeout_s", 8))
    payload, mime, upload_mode = upload_file(info)
    session, _ = build_session(settings, proxy_override)
    started = time.perf_counter()
    try:
        data, _ = _call_gradio_space(
            session, HF_ARKIIT_HOST, HF_ARKIIT_API, payload, mime,
            connect_timeout=connect_timeout, read_timeout=read_timeout, provider=provider,
        )
        probability, details = parse_hf_arkiit_payload(data)
        result = _space_result(
            provider, "https://huggingface.co/spaces/arkiitkgp/ai-image-detector",
            probability, details, len(payload), upload_mode, time.perf_counter() - started,
        )
        result["summary"] = (
            f"Organika SDXL Detector（HF Space）判定 {details.get('native_label')}，"
            f"AI 概率 {probability * 100:.1f}%（较老模型，权重较低）。"
        )
        return result
    finally:
        session.close()


def run_isgenai(info: ImageInfo, settings: dict, proxy_override: str | None = None) -> dict:
    cfg = settings.get("online", {})
    read_timeout = float(cfg.get("isgenai_timeout_s", 70))
    connect_timeout = float(settings.get("network", {}).get("connect_timeout_s", 8))
    max_retries = max(0, min(2, int(cfg.get("isgenai_max_retries", 1))))
    payload, mime, upload_mode = upload_file(info)
    session, _ = build_session(settings, proxy_override)
    started = time.perf_counter()
    try:
        response = None
        for attempt in range(max_retries + 1):
            response = session.post(
                ISGENAI_CHECK_URL,
                files={"file": ("image.jpg", payload, mime)},
                data={"privacy": "private", "public_receipt": "false"},
                timeout=(connect_timeout, read_timeout),
            )
            if response.status_code not in (429, 503) or attempt >= max_retries:
                break
            # Respect the documented bounded retry; never wait indefinitely.
            try:
                retry_after = float(response.headers.get("Retry-After", "1"))
            except (TypeError, ValueError):
                retry_after = 1.0
            time.sleep(max(0.0, min(4.0, retry_after)))
        assert response is not None
        if response.status_code != 200:
            if response.status_code == 429:
                raise EngineError(
                    "rate_limited",
                    "isGenAI 共享容量繁忙（HTTP 429）；已按 Retry-After 做有限重试，仍不可用。",
                    detail=response_error(response),
                )
            raise _status_error("isGenAI", response)
        try:
            body = response.json()
        except ValueError as exc:
            raise EngineError("bad_response", "isGenAI 返回了非 JSON 响应。") from exc
        probability, details = parse_isgenai(body)
        if probability is None and isgenai_scan_failed(details):
            public = details.get("public_result") or {}
            raise EngineError(
                "upstream_scan_failed",
                "isGenAI 返回 HTTP 200，但上游检测器本次未完成扫描（SCAN FAILED）；已从融合排除并保留其他来源。",
                detail=short_error_text(str(public.get("summary") or public.get("headline") or ""), 220),
            )
        details.update({"upload_mode": upload_mode, "upload_bytes": len(payload), "http_status": 200, "attempts": attempt + 1})
        providers = " / ".join(details.get("upstream_probabilistic_detectors") or []) or "无数值适配器"
        if probability is not None:
            summary = f"isGenAI 聚合结果：上游 {providers} 返回 AI 概率 {probability * 100:.1f}%。"
        else:
            public = details.get("public_result") or {}
            summary = (
                "isGenAI 未返回数值型概率"
                + (f"（{public.get('headline')}）" if public.get("headline") else "")
                + "；该来源本次不计入数值融合。"
            )
        return {
            "ai_probability": probability,
            "score_type": details["score_type"],
            "summary": summary,
            "source": "https://isgenai.com/",
            "details": details,
            "_network_ms": round((time.perf_counter() - started) * 1000, 1),
        }
    except requests.Timeout as exc:
        raise EngineError("online_timeout", f"isGenAI 在 {read_timeout:.0f} 秒内未响应，已降级为其他证据来源。") from exc
    except requests.RequestException as exc:
        raise EngineError("online_unreachable", "无法连接 isGenAI，请检查网络或代理。", detail=short_error_text(str(exc), 220)) from exc
    finally:
        session.close()


def _status_error(provider: str, response: requests.Response) -> EngineError:
    if response.status_code == 402:
        return EngineError(
            "rate_limited",
            f"{provider} 的免费访客额度已耗尽（HTTP 402），已跳过该来源并保留其他检测结果。",
            detail=response_error(response),
        )
    if response.status_code == 429:
        return EngineError("rate_limited", f"{provider} 返回 429：免费额度或请求频率受限，已跳过该来源。", detail=response_error(response))
    if response.status_code in (401, 403):
        return EngineError("access_denied", f"{provider} 拒绝本次访问（HTTP {response.status_code}），可能触发站点访问限制。", detail=response_error(response))
    return EngineError("online_http_error", f"{provider} 请求失败：{response_error(response, 160)}")


def run_wasitai(info: ImageInfo, settings: dict, proxy_override: str | None = None) -> dict:
    cfg = settings.get("online", {})
    timeout = float(cfg.get("wasitai_timeout_s", 55))
    connect_timeout = float(settings.get("network", {}).get("connect_timeout_s", 8))
    payload, mime, upload_mode = upload_file(info)
    session, _ = build_session(settings, proxy_override)
    started = time.perf_counter()
    try:
        try:
            # Ordinary browser-like visit establishes any guest cookie the site may issue.
            session.get(WASITAI_URL, timeout=(connect_timeout, 20))
        except requests.RequestException:
            pass
        response = session.post(
            WASITAI_CHECK_URL,
            files={"file": ("image.jpg", payload, mime)},
            headers={
                "Accept": "application/json",
                "Origin": "https://wasitai.com",
                "Referer": WASITAI_URL,
                "X-Requested-With": "XMLHttpRequest",
            },
            timeout=(connect_timeout, timeout),
        )
        if response.status_code != 200:
            raise _status_error("WasItAI", response)
        try:
            body = response.json()
        except ValueError as exc:
            raise EngineError("bad_response", "WasItAI 返回了非 JSON 页面（可能更新了接口或要求浏览器验证）。") from exc
        pseudo, details = parse_wasitai(body)
        raw = details["raw"]
        direction = "AI 生成" if raw["isItAi"] else "非 AI 生成"
        summary = f"WasItAI 判定：{direction}（置信档 {details['confidence_bucket']}）。{raw['classificationDescription']}"
        details.update({"upload_mode": upload_mode, "upload_bytes": len(payload), "http_status": 200})
        return {
            "ai_probability": pseudo,
            "score_type": details["score_type"],
            "summary": summary,
            "source": "https://wasitai.com/",
            "details": details,
            "_network_ms": round((time.perf_counter() - started) * 1000, 1),
        }
    except requests.Timeout as exc:
        raise EngineError("online_timeout", f"WasItAI 在 {timeout:.0f} 秒内未响应，已降级为其他证据来源。") from exc
    except requests.RequestException as exc:
        raise EngineError("online_unreachable", "无法连接 WasItAI，请检查网络或代理。", detail=short_error_text(str(exc), 200)) from exc
    finally:
        session.close()


def run_illuminarty(info: ImageInfo, settings: dict, proxy_override: str | None = None) -> dict:
    cfg = settings.get("online", {})
    timeout = float(cfg.get("illuminarty_timeout_s", 65))
    connect_timeout = float(settings.get("network", {}).get("connect_timeout_s", 8))
    payload, mime, upload_mode = upload_file(info)
    session, _ = build_session(settings, proxy_override)
    started = time.perf_counter()
    try:
        try:
            session.get(ILLUMINARTY_URL, timeout=(connect_timeout, 20))
        except requests.RequestException:
            pass
        response = session.post(
            ILLUMINARTY_CHECK_URL,
            files={"file": ("image.jpg", payload, mime)},
            headers={
                "Accept": "application/json",
                "Origin": "https://app.illuminarty.ai",
                "Referer": ILLUMINARTY_URL,
            },
            timeout=(connect_timeout, timeout),
        )
        if response.status_code != 200:
            raise _status_error("Illuminarty", response)
        try:
            body = response.json()
        except ValueError as exc:
            raise EngineError("bad_response", "Illuminarty 返回了非 JSON 页面（可能更新了接口或要求浏览器验证）。") from exc
        probability, details = parse_illuminarty(body)
        details.update({"upload_mode": upload_mode, "upload_bytes": len(payload), "http_status": 200})
        return {
            "ai_probability": probability,
            "score_type": details["score_type"],
            "summary": f"Illuminarty 网页端返回 AI 概率 {probability * 100:.1f}%（仅数值，无解释字段）。",
            "source": "https://illuminarty.ai/",
            "details": details,
            "_network_ms": round((time.perf_counter() - started) * 1000, 1),
        }
    except requests.Timeout as exc:
        raise EngineError("online_timeout", f"Illuminarty 在 {timeout:.0f} 秒内未响应，已降级为其他证据来源。") from exc
    except requests.RequestException as exc:
        raise EngineError("online_unreachable", "无法连接 Illuminarty，请检查网络或代理。", detail=short_error_text(str(exc), 200)) from exc
    finally:
        session.close()


ONLINE_RUNNERS = {
    "wasitai": run_wasitai,
    "illuminarty": run_illuminarty,
    "isgenai": run_isgenai,
    "hf_hussein": run_hf_hussein,
    "hf_wiltodelta": run_hf_wiltodelta,
    "hf_arkiit": run_hf_arkiit,
}


def run_online_engine(engine_id: str, info: ImageInfo, settings: dict, proxy_override: str | None = None) -> dict:
    if engine_id not in ONLINE_RUNNERS:
        raise EngineError("unknown_engine", f"未知的在线引擎：{engine_id}")
    payload = ONLINE_RUNNERS[engine_id](info, settings, proxy_override)
    payload["_engine_meta"] = dict(ENGINE_BY_ID[engine_id])
    return payload
