from __future__ import annotations

import json

import pytest

from aidetector.engines import llm
from aidetector.errors import EngineError
from aidetector.imaging import load_image_info

from .conftest import FIXTURES


VALID_ANALYSIS = {
    "ai_probability": 0.76,
    "verdict": "likely_ai",
    "confidence": "medium",
    "findings": ["结构细节有轻微不一致", "文字边缘异常", "光照整体合理", "仍有压缩伪影可能"],
    "alternative_explanation": "真实照片经过压缩或降噪。",
    "summary": "整体较可能是 AI 生成，但应保留不确定性。",
}


class _FakeResponse:
    def __init__(self, status=200, body=None, text=""):
        self.status_code = status
        self._body = body
        self.text = text
        self.headers = {"Content-Type": "application/json"}

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


class _FakeSession:
    def __init__(self, response):
        self.response = response
        self.calls = []
        self.closed = False

    def post(self, url, *, headers, json, timeout):
        self.calls.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        return self.response

    def close(self):
        self.closed = True


def test_parse_json_object_handles_fences_and_surrounding_text():
    assert llm.parse_json_object('```json\n{"ai_probability": 0.7}\n```') == {"ai_probability": 0.7}
    assert llm.parse_json_object('Here is the result: {"a": 1} thanks') == {"a": 1}
    with pytest.raises(ValueError):
        llm.parse_json_object("no object here")


def test_parse_vision_analysis_validates_and_limits_fields():
    raw = json.dumps(VALID_ANALYSIS, ensure_ascii=False)
    probability, details = llm.parse_vision_analysis(VALID_ANALYSIS, raw)
    assert probability == 0.76
    assert details["model_verdict"] == "likely_ai"
    assert len(details["findings"]) == 4
    assert details["alternative_explanation"]
    assert details["raw_content"]
    assert details["score_type"] == "llm_self_reported_probability"
    with pytest.raises(EngineError) as exc:
        llm.parse_vision_analysis({**VALID_ANALYSIS, "ai_probability": 1.2}, raw)
    assert exc.value.code == "bad_response"
    with pytest.raises(EngineError):
        llm.parse_vision_analysis({**VALID_ANALYSIS, "ai_probability": True}, raw)
    normalized = llm.parse_vision_analysis({**VALID_ANALYSIS, "findings": ["a"] * 10, "verdict": "weird"}, raw)[1]
    assert len(normalized["findings"]) == 4
    assert normalized["model_verdict"] in {"ai_generated", "likely_ai", "uncertain", "likely_real", "real"}


def test_vision_model_request_uses_expected_model_image_and_returns_score(monkeypatch, settings):
    body = {
        "choices": [{"message": {"role": "assistant", "content": json.dumps(VALID_ANALYSIS, ensure_ascii=False)}, "finish_reason": "stop"}],
        "model": "gpt-6.3-astra",
        "usage": {"prompt_tokens": 500, "completion_tokens": 100, "total_tokens": 600},
    }
    fake = _FakeSession(_FakeResponse(200, body))
    monkeypatch.setattr(llm, "build_session", lambda settings, override=None: (fake, None))
    monkeypatch.setattr(llm, "read_api_key", lambda settings, provider: "sk-test-secret-1234567890")
    info = load_image_info(FIXTURES / "generated" / "flux2_pro.jpg")
    result = llm.run_vision_engine("flagship", info, settings)
    assert result["ai_probability"] == 0.76
    assert result["details"]["model_requested"] == "gpt-6.3-astra"
    assert result["details"]["model_returned"] == "gpt-6.3-astra"
    assert "sk-test-secret" not in json.dumps(result, ensure_ascii=False)
    assert fake.closed is True
    call = fake.calls[0]
    assert call["url"] == "https://surplustoken.com/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer sk-test-secret-1234567890"
    assert call["json"]["model"] == "gpt-6.3-astra"
    content = call["json"]["messages"][0]["content"]
    assert content[0]["type"] == "text" and "JSON" in content[0]["text"]
    assert content[1]["type"] == "image_url" and content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert result["details"]["image_upload_bytes"] == len(__import__("base64").b64decode(content[1]["image_url"]["url"].split(",", 1)[1]))


def test_three_role_slots_resolve_configured_model_names_and_urls(monkeypatch, settings):
    fake = _FakeSession(_FakeResponse(200, {
        "choices": [{"message": {"content": json.dumps(VALID_ANALYSIS)}, "finish_reason": "stop"}],
        "model": "whatever-the-gateway-returns",
    }))
    monkeypatch.setattr(llm, "build_session", lambda settings, override=None: (fake, None))
    monkeypatch.setattr(llm, "read_api_key", lambda settings, provider: "sk-test-secret-1234567890")
    info = load_image_info(FIXTURES / "generated" / "flux2_pro.jpg")
    llm.run_vision_engine("screening", info, settings)
    llm.run_vision_engine("light", info, settings)
    assert fake.calls[0]["json"]["model"] == "deepseek-flash"
    assert fake.calls[0]["url"] == "https://api.deepseek.com/v1/chat/completions"
    assert fake.calls[1]["json"]["model"] == "gpt-6.2-sol"
    assert fake.calls[1]["url"] == "https://surplustoken.com/v1/chat/completions"


def test_auth_error_detail_redacts_the_api_key(monkeypatch, settings):
    secret = "sk-test-secret-1234567890"
    fake = _FakeSession(_FakeResponse(401, {"error": {"message": "bad key " + secret}}, "bad key " + secret))
    monkeypatch.setattr(llm, "build_session", lambda settings, override=None: (fake, None))
    monkeypatch.setattr(llm, "read_api_key", lambda settings, provider: secret)
    info = load_image_info(FIXTURES / "generated" / "flux2_pro.jpg")
    with pytest.raises(EngineError) as exc:
        llm.run_vision_engine("flagship", info, settings)
    error = exc.value
    assert error.code == "api_auth_failed"
    assert secret not in json.dumps(error.as_dict(), ensure_ascii=False)
    assert "[REDACTED]" in (error.detail or "")
    assert fake.closed is True


def test_empty_final_content_is_reported_as_empty_response(monkeypatch, settings):
    fake = _FakeSession(_FakeResponse(200, {
        "choices": [{"message": {"content": "", "reasoning_content": "still thinking"}, "finish_reason": "length"}],
        "model": "deepseek-flash",
    }))
    monkeypatch.setattr(llm, "build_session", lambda settings, override=None: (fake, None))
    monkeypatch.setattr(llm, "read_api_key", lambda settings, provider: "sk-test-secret-1234567890")
    info = load_image_info(FIXTURES / "generated" / "flux2_pro.jpg")
    with pytest.raises(EngineError) as exc:
        llm.run_vision_engine("screening", info, settings)
    assert exc.value.code == "empty_response"
    assert fake.closed is True
