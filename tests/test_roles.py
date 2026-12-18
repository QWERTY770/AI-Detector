from __future__ import annotations

from aidetector.aggregation import ENGINE_PROFILES
from aidetector.config import ENGINE_BY_ID, ENGINE_ORDER, PRESETS, engine_metadata, load_settings
from aidetector.engines import llm


def test_balanced_uses_light_slot_and_deep_adds_flagship_slot():
    assert "light" in PRESETS["balanced"]
    assert "flagship" not in PRESETS["balanced"]
    assert {"light", "flagship"} <= set(PRESETS["deep"])
    assert set(PRESETS["balanced"]) < set(PRESETS["deep"])
    assert len(PRESETS["deep"]) == len(ENGINE_ORDER)
    assert ENGINE_BY_ID["light"]["name"] == "轻量视觉模型"
    assert ENGINE_BY_ID["flagship"]["name"] == "旗舰精查模型"
    assert ENGINE_ORDER.index("light") < ENGINE_ORDER.index("flagship")


def test_astra_is_weighted_as_the_stronger_more_trusted_visual_model():
    light = ENGINE_PROFILES["light"]
    flagship = ENGINE_PROFILES["flagship"]
    assert flagship["weight"] > light["weight"]
    assert flagship["temper"] < light["temper"]


def test_prompt_roles_do_not_call_sol_a_second_expert_or_astra_lightweight():
    assert "轻量" in llm.PROMPTS["light"]
    assert "旗" in llm.PROMPTS["flagship"] or "更强" in llm.PROMPTS["flagship"] or "规模更大" in llm.PROMPTS["flagship"]
    assert "第二" not in llm.PROMPTS["light"]
    assert llm.PROMPT_VERSION == "forensics-v2"


def test_all_six_online_detectors_are_in_balanced_and_deep():
    online = {"wasitai", "illuminarty", "isgenai", "hf_hussein", "hf_wiltodelta", "hf_arkiit"}
    assert online <= set(PRESETS["balanced"])
    assert online <= set(PRESETS["deep"])
    for engine_id in online:
        assert ENGINE_BY_ID[engine_id]["category"] == "online_detector"
        assert ENGINE_BY_ID[engine_id]["group"] == "online_detectors"


def test_example_config_labels_are_display_only_not_catalog_hardcoding():
    settings = load_settings()
    assert ENGINE_BY_ID["screening"]["name"] == "视觉初筛模型"
    assert engine_metadata("screening", settings)["name"] == settings["vision_models"]["screening"]["label"]
    assert engine_metadata("light", settings)["name"] == "轻量视觉 · Sol"
    assert engine_metadata("flagship", settings)["name"] == "旗舰精查 · Astra"
