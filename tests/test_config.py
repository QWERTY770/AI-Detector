from __future__ import annotations

import copy
import json

import pytest

from aidetector.config import (
    ENGINE_BY_ID,
    PRESETS,
    api_key_source,
    load_settings,
    read_api_key,
)
from aidetector.engines import llm
from aidetector.errors import ConfigError, EngineError, InputError
from aidetector.imaging import load_image_info
from aidetector.orchestrator import resolve_requested_engines

from .conftest import FIXTURES, ROOT


def _example() -> dict:
    return json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))


def _write(tmp_path, name: str, cfg: dict):
    path = tmp_path / name
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


class _Response:
    status_code = 200

    def __init__(self, model: str):
        self._body = {
            "model": model,
            "choices": [{"message": {"content": json.dumps({
                "ai_probability": 0.5, "verdict": "uncertain", "confidence": "low",
                "findings": ["test"], "alternative_explanation": "test", "summary": "test",
            })}, "finish_reason": "stop"}],
        }

    def json(self):
        return self._body


class _Session:
    def __init__(self):
        self.calls = []

    def post(self, url, *, headers, json, timeout):
        self.calls.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        return _Response(json["model"])

    def close(self):
        pass


def test_example_config_has_three_independent_role_slots_and_no_provider_map():
    cfg = _example()
    assert "vision_models" in cfg and "apis" not in cfg
    assert set(cfg["vision_models"]) == {"screening", "light", "flagship"}
    for slot, item in cfg["vision_models"].items():
        for key in ("base_url", "model", "api_key", "api_key_env", "api_key_file", "timeout_s", "max_tokens"):
            assert key in item, (slot, key)
        assert isinstance(item["base_url"], str) and item["base_url"].startswith("https://")
        assert isinstance(item["model"], str) and item["model"]
    # One official endpoint and the user's relay are both just examples here.
    assert cfg["vision_models"]["screening"]["base_url"] == "https://api.deepseek.com/v1"
    assert cfg["vision_models"]["light"]["base_url"] == "https://surplustoken.com/v1"
    assert cfg["vision_models"]["flagship"]["base_url"] == "https://surplustoken.com/v1"


def test_each_slot_can_use_a_different_endpoint_model_and_key(monkeypatch, tmp_path):
    monkeypatch.setenv("AIDETECTOR_TEST_FLAG_KEY", "flag-key-from-env")
    (tmp_path / "light.key").write_text("light-key-from-file\n", encoding="utf-8")
    cfg = {
        "vision_models": {
            "screening": {
                "label": "screen label", "base_url": "https://screen.example/v1", "model": "screen-model-x",
                "api_key": "screen-literal-key", "api_key_env": "", "api_key_file": "",
            },
            "light": {
                "label": "light label", "base_url": "https://light.example/openai/v1", "model": "light-model-y",
                "api_key": "", "api_key_env": "", "api_key_file": "light.key",
            },
            "flagship": {
                "label": "flagship label", "base_url": "https://flagship.example/v1/", "model": "flagship-model-z",
                "api_key": "", "api_key_env": "AIDETECTOR_TEST_FLAG_KEY", "api_key_file": "ignored.key",
            },
        }
    }
    config_path = _write(tmp_path, "roles.json", cfg)
    settings = load_settings(config_path)
    assert settings["_config_source"] == "explicit"
    assert read_api_key(settings, "screening") == "screen-literal-key"
    assert read_api_key(settings, "light") == "light-key-from-file"
    assert read_api_key(settings, "flagship") == "flag-key-from-env"
    assert api_key_source(settings, "screening") == "配置项 api_key"
    assert api_key_source(settings, "light").endswith("light.key")
    assert api_key_source(settings, "flagship") == "环境变量 AIDETECTOR_TEST_FLAG_KEY"
    assert settings["vision_models"]["screening"]["base_url"] != settings["vision_models"]["light"]["base_url"]

    fake = _Session()
    monkeypatch.setattr(llm, "build_session", lambda settings, override=None: (fake, None))
    info = load_image_info(FIXTURES / "generated" / "flux2_pro.jpg")
    for slot in ("screening", "light", "flagship"):
        result = llm.run_vision_engine(slot, info, settings)
        assert result["details"]["role"] == slot
        assert result["details"]["provider_label"] == cfg["vision_models"][slot]["label"]
    assert [call["url"] for call in fake.calls] == [
        "https://screen.example/v1/chat/completions",
        "https://light.example/openai/v1/chat/completions",
        "https://flagship.example/v1/chat/completions",
    ]
    assert [call["json"]["model"] for call in fake.calls] == ["screen-model-x", "light-model-y", "flagship-model-z"]
    assert [call["headers"]["Authorization"] for call in fake.calls] == [
        "Bearer screen-literal-key", "Bearer light-key-from-file", "Bearer flag-key-from-env",
    ]
    joined = json.dumps(fake.calls, ensure_ascii=False)
    # The actual provider calls contain keys, but engine results must not.
    for secret in ("screen-literal-key", "light-key-from-file", "flag-key-from-env"):
        assert secret in joined
        result = llm.run_vision_engine("screening" if secret == "screen-literal-key" else "light" if "light" in secret else "flagship", info, settings)
        assert secret not in json.dumps(result, ensure_ascii=False)


def test_key_precedence_env_then_literal_then_file(monkeypatch, tmp_path):
    keyfile = tmp_path / "slot.key"
    keyfile.write_text("file-secret\n", encoding="utf-8")
    monkeypatch.setenv("AIDETECTOR_TEST_PRECEDENCE", "env-secret")
    cfg = _example()
    cfg["vision_models"]["light"].update({
        "api_key": "literal-secret", "api_key_env": "AIDETECTOR_TEST_PRECEDENCE", "api_key_file": str(keyfile),
    })
    settings = load_settings(_write(tmp_path, "precedence.json", cfg))
    assert read_api_key(settings, "light") == "env-secret"
    monkeypatch.delenv("AIDETECTOR_TEST_PRECEDENCE")
    assert read_api_key(settings, "light") == "literal-secret"
    settings["vision_models"]["light"]["api_key"] = ""
    assert read_api_key(settings, "light") == "file-secret"


def test_missing_slot_credentials_or_fields_give_clear_errors(monkeypatch, tmp_path, settings):
    info = load_image_info(FIXTURES / "generated" / "flux2_pro.jpg")
    # Partial new-format config gets generic defaults for missing slots.
    path = _write(tmp_path, "partial.json", {"vision_models": {
        "screening": copy.deepcopy(settings["vision_models"]["screening"]),
    }})
    partial = load_settings(path)
    with pytest.raises(EngineError) as exc:
        llm.run_vision_engine("flagship", info, partial)
    assert exc.value.code == "missing_model_config"
    assert "vision_models.flagship" in exc.value.message
    # Existing slot but no usable credential.
    monkeypatch.delenv(partial["vision_models"]["screening"].get("api_key_env", ""), raising=False)
    partial["vision_models"]["screening"]["api_key"] = ""
    partial["vision_models"]["screening"]["api_key_file"] = ""
    with pytest.raises(EngineError) as exc:
        llm.run_vision_engine("screening", info, partial)
    assert exc.value.code == "missing_api_key"
    assert "vision_models.screening" in exc.value.message


def test_explicit_missing_config_is_an_error(tmp_path):
    with pytest.raises(ConfigError) as exc:
        load_settings(tmp_path / "nope.json")
    assert exc.value.code == "config_not_found"


def test_unsupported_provider_map_config_is_rejected_clearly(tmp_path):
    old_shape = {"apis": {"some_provider": {"base_url": "https://example.test/v1", "model": "some-model"}}}
    with pytest.raises(ConfigError) as exc:
        load_settings(_write(tmp_path, "old.json", old_shape))
    assert exc.value.code == "unknown_config_key"
    assert "apis" in exc.value.message and "vision_models" in exc.value.message


def test_old_engine_ids_are_not_aliases_and_are_rejected():
    for old_name in ("deepseek", "sol", "astra"):
        with pytest.raises(InputError) as exc:
            resolve_requested_engines("offline", [old_name])
        assert exc.value.code == "unknown_engine"
    requested, _ = resolve_requested_engines("offline", ["flagship", "light"])
    assert requested == ["light", "flagship"]


def test_live_example_slots_load_with_the_three_keys(settings):
    assert settings["_config_source"] in {"local_config", "example_fallback"}
    assert read_api_key(settings, "screening")
    assert read_api_key(settings, "light")
    assert read_api_key(settings, "flagship")
    assert "light" in PRESETS["balanced"] and "flagship" not in PRESETS["balanced"]
    assert ENGINE_BY_ID["light"]["group"] == "vision_models"
