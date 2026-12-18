from __future__ import annotations

import pytest
import requests

from aidetector.engines.online import (
    ONLINE_RUNNERS, _status_error, isgenai_scan_failed, parse_hf_arkiit_payload, parse_hf_hussein_payload,
    parse_hf_wiltodelta_payload, parse_illuminarty, parse_isgenai, parse_wasitai,
)
from aidetector.config import ONLINE_DETECTOR_IDS
from aidetector.errors import EngineError


def test_parse_wasitai_observed_shape_and_ordinal_mapping():
    payload = {
        "isItAi": True,
        "imageForShare": None,
        "classificationDescription": "We are quite confident that this image, or part of it, was created by AI.",
        "classificationSliderBlock": 2,
        "requestId": "abc",
        "classifierModelUsed": "Horus-V",
        "askUserForImageSubmission": False,
    }
    probability, details = parse_wasitai(payload)
    assert probability == 0.88
    assert details["raw"]["isItAi"] is True
    assert details["native_model"] == "Horus-V"
    assert details["score_type"] == "vendor_ordinal_mapped"
    assert details["pseudo_probability"] == 0.88
    assert parse_wasitai({**payload, "isItAi": False})[0] == 0.12
    assert parse_wasitai({**payload, "classificationSliderBlock": 1})[0] == 0.70
    assert parse_wasitai({**payload, "classificationSliderBlock": 0})[0] == 0.58


def test_parse_wasitai_rejects_bad_shapes():
    with pytest.raises(EngineError) as exc:
        parse_wasitai({"classificationSliderBlock": 2})
    assert exc.value.code == "bad_response"
    with pytest.raises(EngineError):
        parse_wasitai("not a dict")


def test_parse_illuminarty_observed_shape_and_validation():
    probability, details = parse_illuminarty({"data": {"probability": 0.895, "details": {}}, "status": "success"})
    assert probability == 0.895
    assert details["score_type"] == "vendor_numeric_probability"
    assert details["raw"]["status"] == "success"
    for bad in ({"data": {"probability": 1.3}}, {"data": {"probability": True}}, {"data": {}}, {}):
        with pytest.raises(EngineError):
            parse_illuminarty(bad)


def test_402_guest_credits_exhausted_is_a_clean_partial_failure():
    response = requests.Response()
    response.status_code = 402
    response._content = b'{"detail":{"error":"guest_credits_exhausted"}}'
    response.headers["Content-Type"] = "application/json"
    error = _status_error("WasItAI", response)
    assert error.code == "rate_limited"
    assert "额度" in error.message and "其他检测结果" in error.message
    assert "guest_credits_exhausted" in (error.detail or "")


def test_all_six_online_runner_ids_are_registered():
    assert set(ONLINE_RUNNERS) == set(ONLINE_DETECTOR_IDS)
    assert len(ONLINE_RUNNERS) == 6


def _isgenai_payload(score=0.91, include_numeric=True):
    evidence = [
        {
            "class": "probabilistic_detector", "provider": "sightengine",
            "mechanism": "sightengine_genai", "outcome": "detected", "strength": "moderate",
            "directness": "circumstantial", "summary": "The image detector found signs of AI generation.",
            "details": {"score": score, "type_keys": ["ai_generated"]},
        },
    ] if include_numeric else [
        {"class": "declarative_metadata", "provider": "local", "mechanism": "c2pa", "outcome": "not_detected"}
    ]
    return {
        "schema": "isgenai.check.v1", "id": "chk_test",
        "input": {"kind": "file", "privacy": "private", "file_name": "image.jpg"},
        "verdict": {"code": "ORIGIN_UNRESOLVED", "label": "Origin unresolved", "summary": "Weak signals.", "confidence": "low"},
        "public_result": {"headline": "LIKELY AI", "basis": "Visual scan", "summary": "An estimate.", "caveat": "Not proof."},
        "evidence": evidence,
        "adapter_runs": [
            {"adapter": "local_c2pa", "status": "available", "outcome": "NO_C2PA_MANIFEST", "duration_ms": 4},
            {"adapter": "openai_content_provenance", "status": "not_configured", "duration_ms": 0},
            {"adapter": "sightengine_genai", "status": "available", "outcome": "likely_ai_generated", "duration_ms": 1700},
        ],
    }


def test_parse_isgenai_extracts_numeric_probabilistic_evidence():
    probability, details = parse_isgenai(_isgenai_payload())
    assert probability == 0.91
    assert details["upstream_probabilistic_detectors"] == ["sightengine"]
    assert details["score_type"] == "isgenai_probabilistic_detector_mean"
    assert details["privacy_requested"] == "private"
    assert details["numeric_evidence"][0]["provider"] == "sightengine"
    assert any(a["adapter"] == "sightengine_genai" for a in details["adapter_summary"])


def test_parse_isgenai_without_numeric_detector_is_not_forced_to_a_score():
    probability, details = parse_isgenai(_isgenai_payload(include_numeric=False))
    assert probability is None
    assert details["upstream_probabilistic_detectors"] == []
    assert details["numeric_evidence"] == []
    with pytest.raises(EngineError) as exc:
        parse_isgenai({"schema": "wrong"})
    assert exc.value.code == "bad_response"


def test_isgenai_http_200_with_scan_failed_is_an_error_not_neutral():
    payload = _isgenai_payload(include_numeric=False)
    payload["public_result"] = {"headline": "SCAN FAILED", "basis": "Unavailable", "summary": "Detector capacity was unavailable.", "caveat": "Not a verdict."}
    probability, details = parse_isgenai(payload)
    assert probability is None
    assert isgenai_scan_failed(details) is True
    normal = parse_isgenai(_isgenai_payload(include_numeric=False))[1]
    assert isgenai_scan_failed(normal) is False


def test_parse_hf_hussein_uses_ai_class_confidence_and_handles_rendered_fallback():
    data = [
        "<div>REAL PHOTOGRAPH</div>",
        {"visible": True, "value": {"label": "Real", "confidences": [
            {"label": "Real", "confidence": 0.9683}, {"label": "AI-generated", "confidence": 0.0317}
        ]}, "__type__": "update"},
        {"value": {"path": "/tmp/a.webp"}},
        "| Probability of AI generation | **3.2%** |\n| Decision threshold | 0.71 |\n| Calibration | temperature 1.28 |",
        {"visible": True},
    ]
    probability, details = parse_hf_hussein_payload(data)
    assert probability == pytest.approx(0.0317)
    assert details["native_label"] == "AI-generated"
    assert "温度" not in details["calibration_notes"] or "temperature" in details["calibration_notes"]
    fallback = ["<div>calibrated probability of AI generation 12.5%</div>"]
    assert parse_hf_hussein_payload(fallback)[0] == pytest.approx(0.125)
    with pytest.raises(EngineError):
        parse_hf_hussein_payload(["no confidence here"])


def test_parse_hf_wiltodelta_extracts_structured_probability_and_attribution():
    data = [
        "### Likely AI-generated (97.0%)",
        {
            "label": "flux", "version_subfamily": "flux:flux_1_dev", "fine_subfamily": "flux:flux_2_pro_jpeg",
            "reason": "classified", "confidence": 0.9356, "synthetic_detected": True,
            "synthetic_probability": 0.9695, "watermark_truth": "unknown",
            "model_revision": "multi-provider-source-v11", "claim": "Pixel pipeline attribution, not provenance.",
        },
    ]
    probability, details = parse_hf_wiltodelta_payload(data)
    assert probability == pytest.approx(0.9695)
    assert details["predicted_family"] == "flux"
    assert details["synthetic_detected"] is True
    assert details["fine_subfamily"] == "flux:flux_2_pro_jpeg"
    with pytest.raises(EngineError):
        parse_hf_wiltodelta_payload([{"label": "flux"}])


def test_parse_hf_arkiit_artificial_class_and_label_validation():
    data = [{"label": "artificial", "confidences": [
        {"label": "artificial", "confidence": 0.9998}, {"label": "human", "confidence": 0.0002}
    ]}]
    probability, details = parse_hf_arkiit_payload(data)
    assert probability == pytest.approx(0.9998)
    assert details["native_label"] == "artificial"
    assert details["underlying_model"].startswith("Organika/sdxl-detector")
    wrapped = [{"value": data[0]}]
    assert parse_hf_arkiit_payload(wrapped)[0] == pytest.approx(0.9998)
    with pytest.raises(EngineError):
        parse_hf_arkiit_payload([{"label": "human", "confidences": [{"label": "human", "confidence": 0.99}]}])
