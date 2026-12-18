"""Transparent hierarchical fusion of heterogeneous, uncalibrated signals.

The final percentage is an evidence-weighted screening index, not a
statistically validated probability of authorship. We temper overconfident
softmax outputs, fuse within evidence families, and then weight families so
that adding a second VLM does not drown out independent evidence types.
"""
from __future__ import annotations

import math
from typing import Any

from .config import ENGINE_BY_ID, ENGINE_ORDER, GROUP_BASE_WEIGHTS, GROUP_LABELS, GROUP_ORDER

FUSION_VERSION = "hierarchical-logit-v2"

ENGINE_PROFILES: dict[str, dict[str, float]] = {
    "smogy": {"temper": 1.8, "weight": 0.90},
    "community_forensics": {"temper": 1.0, "weight": 1.30},
    "wasitai": {"temper": 1.0, "weight": 1.00},
    "illuminarty": {"temper": 1.4, "weight": 0.95},
    "isgenai": {"temper": 1.0, "weight": 1.20},
    "hf_hussein": {"temper": 1.15, "weight": 0.70},
    "hf_wiltodelta": {"temper": 1.10, "weight": 0.95},
    "hf_arkiit": {"temper": 1.20, "weight": 0.65},
    "screening": {"temper": 1.4, "weight": 0.80},
    "light": {"temper": 1.35, "weight": 0.90},
    "flagship": {"temper": 1.10, "weight": 1.30},
}

CONFIDENCE_LABELS = {
    "high": "多源证据一致",
    "medium": "证据方向较一致",
    "low": "证据有限或存在分歧",
    "insufficient": "可用证据不足",
}

FUSION_NOTE = (
    "综合百分比是启发式证据加权指数，不是经独立准确性验证的作者概率。"
    "引擎先做 logit 温控与限幅，再在四大证据族内加权平均，最后按证据族固定权重融合；"
    "元数据缺失为中性，失败/未启用的来源不参与加分，也不被当作负面证据。"
)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-min(value, 60.0)))
    z = math.exp(max(value, -60.0))
    return z / (1.0 + z)


def _logit(probability: float) -> float:
    p = _clamp(float(probability), 0.001, 0.999)
    return math.log(p / (1.0 - p))


def verdict_band(probability: float | None) -> dict[str, str]:
    if probability is None:
        return {
            "id": "insufficient",
            "label": "证据不足，无法判定",
            "tone": "neutral",
            "description": "没有足够的可用来源形成判断。",
        }
    p = float(probability)
    if p >= 0.85:
        return {
            "id": "high_ai",
            "label": "高度疑似 AI 生成",
            "tone": "ai",
            "description": "多项证据共同指向生成式 AI；仍应结合原始来源与上下文复核。",
        }
    if p >= 0.65:
        return {
            "id": "leaning_ai",
            "label": "较可能为 AI 生成",
            "tone": "warn",
            "description": "证据整体偏向生成式 AI，但尚未达到多源强一致。",
        }
    if p > 0.35:
        return {
            "id": "uncertain",
            "label": "证据不足，无法判定",
            "tone": "neutral",
            "description": "来源之间分歧较大或信号接近随机，请人工复核。",
        }
    if p > 0.15:
        return {
            "id": "leaning_not_ai",
            "label": "较可能非 AI 生成",
            "tone": "human",
            "description": "证据偏向真实拍摄或非生成式制作，但无法排除局部 AI 编辑。",
        }
    return {
        "id": "low_ai",
        "label": "未发现明显 AI 生成证据",
        "tone": "human",
        "description": "当前有效来源整体不支持 AI 生成；这不等于真实性或来源鉴定。",
    }


def _engine_weight(engine_id: str) -> dict[str, float]:
    return ENGINE_PROFILES.get(engine_id, {"temper": 1.0, "weight": 1.0})


def aggregate_results(results: list[dict], requested_ids: list[str]) -> tuple[dict[str, Any], dict[str, dict]]:
    """Mutate engine entries with their fusion contribution and return assessment/groups."""
    by_id = {item["id"]: item for item in results}
    requested_set = set(requested_ids)
    profiles_available = [eid for eid in requested_ids if eid in by_id and eid != "metadata"]
    requested_groups = {ENGINE_BY_ID[eid]["group"] for eid in requested_ids if eid in ENGINE_BY_ID}
    requested_group_weight = sum(GROUP_BASE_WEIGHTS[g] for g in requested_groups) or 1.0
    group_entries: dict[str, list[dict]] = {g: [] for g in GROUP_ORDER}
    group_effective_weight: dict[str, float] = {}
    group_multiplier: dict[str, float] = {}
    group_base_original: dict[str, float] = {}

    for engine in results:
        engine_id = engine["id"]
        profile = _engine_weight(engine_id)
        fusion = {
            "available": False,
            "weight": profile["weight"] if engine_id != "metadata" else 0.0,
            "temperature": profile["temper"],
            "logit_used": None,
            "limiting": "not requested" if engine_id not in requested_set else None,
        }
        if engine_id not in requested_set:
            fusion["limiting"] = "not_requested"
            engine["fusion"] = fusion
            continue
        if engine.get("status") != "ok":
            fusion["limiting"] = "engine_pending" if engine.get("status") == "pending" else "engine_failed"
            engine["fusion"] = fusion
            continue
        probability = engine.get("ai_probability")
        if probability is None or isinstance(probability, bool):
            fusion["limiting"] = "no_usable_signal"
            engine["fusion"] = fusion
            continue
        probability = _clamp(float(probability), 0.0, 1.0)
        if engine_id == "metadata":
            evidence = engine.get("details", {}).get("evidence", {})
            multiplier = float(evidence.get("group_multiplier", 0.0) or 0.0)
            if multiplier <= 0.0:
                fusion["limiting"] = "neutral_metadata"
                engine["fusion"] = fusion
                continue
            group = "provenance_metadata"
            # Trust reduction for metadata lives in its group weight multiplier,
            # not in the logit: weak camera EXIF must not become extreme evidence.
            logit_used = _clamp(_logit(probability), -6.0, 6.0)
            fusion.update({"available": True, "weight": 1.0, "logit_used": round(logit_used, 6)})
            group_entries[group].append({"id": engine_id, "weight": 1.0, "logit_used": logit_used})
            group_multiplier[group] = multiplier
            group_base_original[group] = GROUP_BASE_WEIGHTS[group]
            group_effective_weight[group] = GROUP_BASE_WEIGHTS[group] * multiplier
        else:
            group = ENGINE_BY_ID[engine_id]["group"]
            logit_used = _clamp(_logit(probability), -6.0, 6.0) / profile["temper"]
            fusion.update({
                "available": True,
                "weight": profile["weight"],
                "logit_used": round(logit_used, 6),
                "tempered_probability": round(_sigmoid(logit_used), 6),
            })
            group_entries[group].append({"id": engine_id, "weight": profile["weight"], "logit_used": logit_used})
            group_base_original[group] = GROUP_BASE_WEIGHTS[group]
            if group not in group_effective_weight:
                group_effective_weight[group] = GROUP_BASE_WEIGHTS[group]
                group_multiplier[group] = 1.0
        engine["fusion"] = fusion

    available_groups = [g for g in GROUP_ORDER if group_entries.get(g)]
    groups_out: dict[str, dict] = {}
    for group in GROUP_ORDER:
        entries = group_entries.get(group, [])
        total_engine_weight = sum(item["weight"] for item in entries)
        group_logit = (
            sum(item["weight"] * item["logit_used"] for item in entries) / total_engine_weight
            if total_engine_weight > 0
            else None
        )
        effective = group_effective_weight.get(group, 0.0) if entries else 0.0
        normalized = (effective / sum(group_effective_weight[g] for g in available_groups)) if entries else 0.0
        groups_out[group] = {
            "id": group,
            "label": GROUP_LABELS.get(group, group),
            "available": bool(entries),
            "base_weight": group_base_original.get(group, GROUP_BASE_WEIGHTS[group]),
            "effective_weight": round(effective, 6),
            "group_multiplier": group_multiplier.get(group, 0.0 if group == "provenance_metadata" else 1.0),
            "normalized_weight": round(normalized, 6),
            "logit_mean": round(group_logit, 6) if group_logit is not None else None,
            "probability": round(_sigmoid(group_logit), 6) if group_logit is not None else None,
            "engine_ids": [item["id"] for item in entries],
        }

    usable_engines = [e for e in results if e.get("fusion", {}).get("available")]
    successes = [e for e in results if e["id"] in requested_set and e.get("status") == "ok"]
    failed = [e for e in results if e["id"] in requested_set and e.get("status") == "error"]
    pending = [e for e in results if e["id"] in requested_set and e.get("status") == "pending"]
    in_progress = bool(pending)
    partial = bool(failed or pending)
    skipped_unrequested = [e for e in results if e["id"] not in requested_set]
    if not available_groups:
        no_evidence_summary = (
            f"检测仍在进行：已完成 {len(requested_ids) - len(pending)}/{len(requested_ids)}，"
            "尚无可用的数值证据；其余来源返回后会自动更新。"
            if pending
            else (
                "当前启用的来源没有提供可量化的 AI 数值证据（例如只有中性元数据或未声明 AI 的 C2PA 清单），无法给出 AI 生成可能性。"
                if successes
                else "没有可用的有效证据来源，无法给出 AI 生成可能性。请检查模型、网络与 API 状态后重试。"
            )
        )
        assessment: dict[str, Any] = {
            "ai_probability": None,
            "percent": None,
            **verdict_band(None),
            "verdict_id": "insufficient",
            "verdict_label": "证据不足，无法判定",
            "tone": "neutral",
            "confidence_id": "insufficient",
            "confidence_label": CONFIDENCE_LABELS["insufficient"],
            "summary": no_evidence_summary,
            "agreement": None,
            "coverage": 0.0,
            "informative_engines": 0,
            "requested_engines": len(requested_ids),
            "successful_engines": len(successes),
            "failed_engines": len(failed),
            "pending_engines": len(pending),
            "completed_engines": len(requested_ids) - len(pending),
            "in_progress": in_progress,
            "partial": partial,
            "fusion_version": FUSION_VERSION,
            "method_note": FUSION_NOTE,
            "groups_used": 0,
            "disagreeing_engines": [],
        }
        assessment.pop("id", None)
        _decorate_failed_weight(groups_out, failed, by_id, pending)
        return assessment, groups_out

    effective_total = sum(group_effective_weight.get(g, 0.0) for g in available_groups)
    overall_logit = sum(
        (group_effective_weight[g] / effective_total) * groups_out[g]["logit_mean"] for g in available_groups
    )
    probability = _sigmoid(overall_logit)
    band = verdict_band(probability)
    engine_weight_total = sum(float(e["fusion"]["weight"]) for e in usable_engines)
    if probability >= 0.5:
        support = sum(float(e["fusion"]["weight"]) for e in usable_engines if float(e["ai_probability"]) >= 0.5)
    else:
        support = sum(float(e["fusion"]["weight"]) for e in usable_engines if float(e["ai_probability"]) < 0.5)
    agreement = support / engine_weight_total if engine_weight_total else 0.0
    available_weight_sum = sum(group_effective_weight.get(g, 0.0) for g in available_groups)
    # Do not give back the coverage credit for metadata that was absent.
    coverage = _clamp(available_weight_sum / requested_group_weight, 0.0, 1.0)
    number_groups = len(available_groups)
    extreme = probability >= 0.85 or probability <= 0.15
    leaning = probability >= 0.65 or probability <= 0.35
    if number_groups >= 3 and coverage >= 0.75 and extreme and agreement >= 0.80:
        confidence_id = "high"
    elif (
        coverage >= 0.55
        and leaning
        and agreement >= 0.68
        and (number_groups >= 2 or (number_groups == 1 and coverage >= 0.72 and agreement >= 0.95))
    ):
        confidence_id = "medium"
    else:
        confidence_id = "low"
    disagreeing = [
        e.get("name") or ENGINE_BY_ID[e["id"]]["name"]
        for e in usable_engines
        if (probability >= 0.5 and float(e["ai_probability"]) < 0.35)
        or (probability < 0.5 and float(e["ai_probability"]) > 0.65)
    ]
    if band["id"] == "uncertain":
        summary = f"可用来源的判断相互分歧或信号接近随机，当前无法可靠判定（加权指数 {probability * 100:.0f}%）。"
    elif band["tone"] == "ai":
        summary = f"汇总 {len(usable_engines)} 个有效来源，整体证据偏向 AI 生成（加权指数 {probability * 100:.0f}%）。"
    else:
        summary = f"汇总 {len(usable_engines)} 个有效来源，整体证据不支持 AI 生成（加权指数 {probability * 100:.0f}%）。"
    if disagreeing:
        summary += f" 有 {len(disagreeing)} 个来源方向明显相反：{'、'.join(disagreeing)}。"
    if pending:
        summary += (
            f" 检测仍在进行：已完成 {len(requested_ids) - len(pending)}/{len(requested_ids)}，"
            "当前为阶段性结果，百分比随后续来源返回自动更新。"
        )
    elif failed:
        summary += " 部分启用来源不可用，本次为不完整结果。"
    assessment = {
        "ai_probability": round(probability, 6),
        "percent": int(round(probability * 100)),
        "verdict_id": band["id"],
        "verdict_label": band["label"],
        "tone": band["tone"],
        "description": band["description"],
        "confidence_id": confidence_id,
        "confidence_label": CONFIDENCE_LABELS[confidence_id],
        "summary": summary,
        "agreement": round(agreement, 4),
        "coverage": round(coverage, 4),
        "informative_engines": len(usable_engines),
        "requested_engines": len(requested_ids),
        "successful_engines": len(successes),
        "failed_engines": len(failed),
        "pending_engines": len(pending),
        "completed_engines": len(requested_ids) - len(pending),
        "in_progress": in_progress,
        "partial": partial,
        "fusion_version": FUSION_VERSION,
        "method_note": FUSION_NOTE,
        "groups_used": number_groups,
        "overall_logit": round(overall_logit, 6),
        "disagreeing_engines": disagreeing,
    }
    _decorate_failed_weight(groups_out, failed, by_id, pending)
    return assessment, groups_out


def _decorate_failed_weight(
    groups_out: dict[str, dict], failed: list[dict], by_id: dict[str, dict], pending: list[dict] | None = None
) -> None:
    for group_id, group in groups_out.items():
        ids = [eid for eid in ENGINE_ORDER if eid in by_id and ENGINE_BY_ID[eid]["group"] == group_id]
        failed_ids = [e["id"] for e in failed if ENGINE_BY_ID[e["id"]]["group"] == group_id]
        pending_ids = [e["id"] for e in pending or [] if ENGINE_BY_ID[e["id"]]["group"] == group_id]
        group["failed_engine_ids"] = failed_ids
        group["pending_engine_ids"] = pending_ids
        group["engine_ids_total"] = ids
