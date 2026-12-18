from __future__ import annotations

import math

from aidetector.engines.local_models import run_local_engine
from aidetector.imaging import load_image_info

from .conftest import FIXTURES


def test_smogy_onnx_runs_on_cpu_and_separates_clear_examples(settings):
    generated = run_local_engine("smogy", load_image_info(FIXTURES / "generated" / "flux2_pro.jpg"), settings)
    real = run_local_engine("smogy", load_image_info(FIXTURES / "real" / "alps.jpg"), settings)
    assert generated["ai_probability"] > 0.95
    assert real["ai_probability"] < 0.05
    assert generated["score_type"] == "model_softmax_probability"
    assert generated["details"]["predicted_label"] == "artificial"
    assert len(generated["details"]["logits"]) == 2
    assert math.isclose(sum(generated["details"]["label_scores"].values()), 1.0, rel_tol=1e-6)
    assert generated["details"]["inference_ms"] >= 0


def test_community_forensics_platt_probability_and_threshold(settings):
    generated = run_local_engine(
        "community_forensics", load_image_info(FIXTURES / "generated" / "flux2_pro.jpg"), settings
    )
    real = run_local_engine("community_forensics", load_image_info(FIXTURES / "real" / "alps.jpg"), settings)
    assert generated["ai_probability"] > 0.8
    assert real["ai_probability"] < 0.05
    assert generated["details"]["above_threshold"] is True
    assert real["details"]["above_threshold"] is False
    assert generated["details"]["decision_threshold"] == 0.65
    assert generated["score_type"] == "model_platt_probability"
    assert isinstance(generated["details"]["raw_logit"], float)


def test_models_disagree_on_a_known_hard_real_portrait(settings):
    # Picsum portrait id 64 is a useful regression fixture: SMOGY is extremely
    # confident AI here while the newer community model leans real. The fusion
    # layer is expected to turn this into low-confidence "uncertain", not a
    # confident verdict.
    info = load_image_info(FIXTURES / "real" / "portrait.jpg")
    smogy = run_local_engine("smogy", info, settings)
    community = run_local_engine("community_forensics", info, settings)
    assert smogy["ai_probability"] > 0.9
    assert community["ai_probability"] < 0.35

