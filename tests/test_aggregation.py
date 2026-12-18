from __future__ import annotations

import pytest

from aidetector.aggregation import aggregate_results, verdict_band
from aidetector.config import ENGINE_BY_ID, ENGINE_ORDER, PRESETS


def _result(engine_id, status="ok", probability=None, details=None):
    return {
        "id": engine_id,
        **{key: ENGINE_BY_ID[engine_id][key] for key in ("name", "category", "group")},
        "status": status,
        "ai_probability": probability,
        "summary": "",
        "error": None if status == "ok" else {"code": "simulated", "message": "simulated failure"},
        "details": details or {},
    }


def _build(requested, probabilities, *, failures=(), metadata_level="none", metadata_details=None):
    results = []
    for engine_id in ENGINE_ORDER:
        if engine_id not in requested:
            results.append(_result(engine_id, "skipped"))
        elif engine_id in failures:
            results.append(_result(engine_id, "error", 0.99))
        elif engine_id == "metadata":
            details = metadata_details or {
                "evidence": {
                    "level": metadata_level,
                    "group_multiplier": {"camera_metadata": 0.5, "generation_parameters": 1.0, "none": 0.0}.get(metadata_level, 0.0),
                }
            }
            results.append(_result(engine_id, "ok", probabilities.get(engine_id), details))
        else:
            results.append(_result(engine_id, "ok", probabilities.get(engine_id)))
    assessment, groups = aggregate_results(results, requested)
    return assessment, groups, results


def test_offline_strong_agreement_is_medium_confidence_not_high():
    assessment, groups, _ = _build(
        ["metadata", "smogy", "community_forensics"],
        {"smogy": 0.99, "community_forensics": 0.95},
    )
    assert assessment["ai_probability"] > 0.85
    assert assessment["confidence_id"] == "medium"
    assert assessment["groups_used"] == 1
    assert assessment["coverage"] == pytest.approx(0.8)
    assert assessment["partial"] is False
    assert groups["forensic_models"]["normalized_weight"] == pytest.approx(1.0)
    assert groups["provenance_metadata"]["available"] is False
    assert sum(g["normalized_weight"] for g in groups.values() if g["available"]) == pytest.approx(1.0, abs=2e-6)


def test_disagreement_becomes_uncertain_and_low_confidence():
    assessment, groups, results = _build(
        ["metadata", "smogy", "community_forensics"],
        {"smogy": 0.9914, "community_forensics": 0.081},
    )
    assert assessment["verdict_id"] == "uncertain"
    assert 0.35 < assessment["ai_probability"] < 0.65
    assert assessment["confidence_id"] == "low"
    assert assessment["agreement"] < 0.8
    assert "SMOGY" in " ".join(assessment["disagreeing_engines"])
    assert groups["forensic_models"]["probability"] == pytest.approx(assessment["ai_probability"], abs=1e-6)
    assert all("fusion" in result for result in results)


def test_three_consistent_evidence_families_can_reach_high_confidence():
    requested = list(PRESETS["deep"])
    assessment, groups, _ = _build(
        requested,
        {
            "smogy": 0.99, "community_forensics": 0.95, "wasitai": 0.88, "illuminarty": 0.90,
            "isgenai": 0.92, "hf_hussein": 0.80, "hf_wiltodelta": 0.90,
            "screening": 0.80, "light": 0.70, "flagship": 0.85,
        },
    )
    assert assessment["ai_probability"] > 0.85
    assert assessment["confidence_id"] == "high"
    assert assessment["confidence_label"] == "多源证据一致"
    assert assessment["groups_used"] == 3
    assert assessment["coverage"] == pytest.approx(0.9)
    assert assessment["agreement"] == 1.0
    assert sum(g["normalized_weight"] for g in groups.values() if g["available"]) == pytest.approx(1.0, abs=2e-6)
    # Adding a second VLM re-weights within the vision family, not the family's
    # fixed 30% share of the overall evidence budget.
    assert groups["vision_models"]["normalized_weight"] == pytest.approx(0.3 / 0.9)


def test_pending_engines_produce_provisional_not_failed_results():
    requested = ["metadata", "smogy", "community_forensics", "light"]
    results = []
    for engine_id in ENGINE_ORDER:
        if engine_id not in requested:
            results.append(_result(engine_id, "skipped"))
        elif engine_id == "light":
            results.append(_result(engine_id, "pending"))
        elif engine_id == "metadata":
            results.append(_result(engine_id, "ok", None, {"evidence": {"group_multiplier": 0.0}}))
        else:
            results.append(_result(engine_id, "ok", 0.95))
    assessment, groups = aggregate_results(results, requested)
    assert assessment["in_progress"] is True
    assert assessment["pending_engines"] == 1
    assert assessment["completed_engines"] == 3
    assert assessment["partial"] is True
    assert assessment["failed_engines"] == 0
    assert assessment["ai_probability"] > 0.85
    assert "检测仍在进行" in assessment["summary"]
    assert "已完成 3/4" in assessment["summary"]
    assert groups["vision_models"]["available"] is False
    light = next(r for r in results if r["id"] == "light")
    assert light["fusion"]["limiting"] == "engine_pending"
    assert groups["vision_models"]["pending_engine_ids"] == ["light"]
    assert assessment["partial"] is True


def test_all_pending_is_in_progress_insufficient_not_a_final_failure():
    # _build marks requested engines with no probability as ok/None, so build
    # explicit pending entries for this edge case.
    results = [_result(eid, "skipped") for eid in ENGINE_ORDER]
    for eid in ("smogy", "light"):
        results[ENGINE_ORDER.index(eid)] = _result(eid, "pending")
    assessment, _ = aggregate_results(results, ["smogy", "light"])
    assert assessment["ai_probability"] is None
    assert assessment["in_progress"] is True
    assert assessment["partial"] is True
    assert assessment["failed_engines"] == 0
    assert "检测仍在进行" in assessment["summary"]


def test_failed_engine_is_excluded_even_if_it_carries_a_score_and_partial_is_flagged():
    requested = ["metadata", "smogy", "community_forensics", "wasitai"]
    clean, _, _ = _build(
        ["metadata", "smogy", "community_forensics"],
        {"smogy": 0.9, "community_forensics": 0.8},
    )
    broken, groups, results = _build(
        requested, {"smogy": 0.9, "community_forensics": 0.8}, failures={"wasitai"}
    )
    assert broken["ai_probability"] == pytest.approx(clean["ai_probability"], abs=1e-9)
    assert broken["partial"] is True
    assert broken["failed_engines"] == 1
    wasitai = next(r for r in results if r["id"] == "wasitai")
    assert wasitai["fusion"]["available"] is False
    assert wasitai["fusion"]["limiting"] == "engine_failed"
    assert groups["online_detectors"]["available"] is False
    # Losing an enabled online group reduces completeness but does not turn
    # into a negative vote for AI or non-AI.
    assert broken["coverage"] < clean["coverage"]


def test_metadata_rule_can_contribute_but_is_downweighted_when_weak():
    local_only, _, _ = _build(["smogy", "community_forensics"], {"smogy": 0.9, "community_forensics": 0.92})
    with_strong_meta, _, _ = _build(
        ["metadata", "smogy", "community_forensics"],
        {"smogy": 0.9, "community_forensics": 0.92, "metadata": 0.97},
        metadata_level="generation_parameters",
    )
    assert with_strong_meta["ai_probability"] > local_only["ai_probability"]
    assert with_strong_meta["groups_used"] == 2

    requested = list(PRESETS["balanced"])
    _, groups, _ = _build(
        requested,
        {
                "metadata": 0.20, "smogy": 0.10, "community_forensics": 0.10, "wasitai": 0.12,
                "illuminarty": 0.10, "isgenai": 0.10, "hf_hussein": 0.10, "hf_wiltodelta": 0.10,
                "hf_arkiit": 0.10, "screening": 0.12, "light": 0.10,
        },
        metadata_level="camera_metadata",
    )
    assert groups["provenance_metadata"]["effective_weight"] == pytest.approx(0.05)
    assert groups["provenance_metadata"]["normalized_weight"] == pytest.approx(0.05 / 0.95, abs=2e-6)


def test_all_failed_is_insufficient_not_zero_percent_or_one_hundred():
    assessment, groups, _ = _build(
        ["smogy", "wasitai"], {"smogy": 0.9, "wasitai": 0.9}, failures={"smogy", "wasitai"}
    )
    assert assessment["ai_probability"] is None
    assert assessment["percent"] is None
    assert assessment["verdict_id"] == "insufficient"
    assert assessment["confidence_id"] == "insufficient"
    assert assessment["partial"] is True
    assert "无法给出" in assessment["summary"]
    assert not any(g["available"] for g in groups.values())


def test_verdict_band_boundaries():
    assert verdict_band(None)["id"] == "insufficient"
    assert verdict_band(0.85)["id"] == "high_ai"
    assert verdict_band(0.849999)["id"] == "leaning_ai"
    assert verdict_band(0.65)["id"] == "leaning_ai"
    assert verdict_band(0.649999)["id"] == "uncertain"
    assert verdict_band(0.5)["id"] == "uncertain"
    assert verdict_band(0.350001)["id"] == "uncertain"
    assert verdict_band(0.35)["id"] == "leaning_not_ai"
    assert verdict_band(0.150001)["id"] == "leaning_not_ai"
    assert verdict_band(0.15)["id"] == "low_ai"
