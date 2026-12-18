from __future__ import annotations

import json
from pathlib import Path

from aidetector.c2pa_validator import c2pa_display_lines, inspect_c2pa
from aidetector.config import load_settings
from aidetector.imaging import load_image_info
from aidetector.metadata import inspect_metadata
from aidetector.orchestrator import scan_image
from aidetector.reporting import format_terminal_summary, render_html_report

from .conftest import FIXTURES

C2PA_DIR = FIXTURES / "c2pa"


def test_native_reader_reads_ai_created_content_credential():
    result = inspect_c2pa(C2PA_DIR / "C.jpg")
    assert result["validator"]["available"] is True
    assert result["validator"]["name"] == "c2pa-python"
    assert result["validator"]["version"]
    assert result["validator"]["sdk_version"]
    assert result["validator"]["remote_manifest_fetch"] is False
    assert result["manifest_present"] is True
    assert result["validation_state"] == "Valid"
    assert result["cryptographically_valid"] is True
    # The bundled test signer is cryptographically valid but not a trusted root.
    assert result["signer_trusted"] is False
    assert result["signer_trust"] == "untrusted"
    assert "signingCredential.untrusted" in result["failure_codes"]
    assert "claimSignature.validated" in result["success_codes"]
    assert "assertion.dataHash.match" in result["success_codes"]
    active = result["active_manifest"]
    assert active["claim_generator"] == "make_test_images/0.33.1 c2pa-rs/0.33.1"
    assert active["authors"] == ["John Doe"]
    assert active["actions"] == [{
        "action": "c2pa.created",
        "software_agent": "Make Test Images 0.33.1",
        "digital_source_type": "http://cv.iptc.org/newscodes/digitalsourcetype/algorithmicMedia",
    }]
    assert "algorithmicMedia" in active["matched_ai_source_types"][0]
    assert active["ai_generated_declared"] is True
    assert result["ai_generated_declared"] is True
    assert result["verified_ai_declaration"] is True
    lines = "\n".join(c2pa_display_lines(result))
    assert "C2PA 内容凭证：Valid" in lines and "untrusted" in lines
    assert "创建" in lines and "algorithmicMedia" in lines and "John Doe" in lines


def test_native_reader_reads_edit_action_chain_and_ingredients_without_ai_claim():
    result = inspect_c2pa(C2PA_DIR / "CA.jpg")
    assert result["manifest_present"] is True
    assert result["validation_state"] == "Valid"
    assert result["cryptographically_valid"] is True
    assert result["signer_trusted"] is False
    active = result["active_manifest"]
    assert [item["action"] for item in active["actions"]] == ["c2pa.opened", "c2pa.color_adjustments"]
    assert active["ai_generated_declared"] is False
    assert active["matched_ai_source_types"] == []
    assert result["verified_ai_declaration"] is False
    assert active["ingredients"][0]["title"] == "A.jpg"
    assert active["ingredients"][0]["relationship"] == "parentOf"
    lines = "\n".join(c2pa_display_lines(result))
    assert "打开已有文件" in lines and "调色" in lines and "A.jpg" in lines


def test_ai_manifest_has_strong_metadata_evidence_only_when_valid():
    metadata = inspect_metadata(load_image_info(C2PA_DIR / "C.jpg"))
    c2pa = metadata["fields"]["c2pa"]
    assert metadata["evidence"]["level"] == "ai_provenance"
    assert metadata["evidence"]["ai_probability"] == 0.97
    assert any(item["code"] == "c2pa_ai_provenance" for item in metadata["signals"])
    assert "C2PA 内容凭证声明 AI/算法生成" in metadata["summary"]
    assert c2pa["verified_ai_declaration"] is True
    # The created image's AI claim is validated cryptographically; signer trust remains separate.
    assert c2pa["signer_trusted"] is False
    assert metadata["evidence"]["level"] != "camera_metadata"


def test_edited_manifest_without_ai_claim_adds_no_ai_probability_signal():
    metadata = inspect_metadata(load_image_info(C2PA_DIR / "CA.jpg"))
    c2pa = metadata["fields"]["c2pa"]
    assert metadata["evidence"]["level"] == "none"
    assert metadata["evidence"]["ai_probability"] is None
    assert c2pa["verified_ai_declaration"] is False
    assert any(item["code"] == "c2pa_valid_manifest" for item in metadata["signals"])
    assert not any(item["code"] == "c2pa_ai_provenance" for item in metadata["signals"])
    assert "未声明 AI/算法生成" in metadata["summary"]


def test_tampered_ai_manifest_is_invalid_and_does_not_raise_ai_evidence(tmp_path):
    raw = bytearray((C2PA_DIR / "C.jpg").read_bytes())
    raw[-10] ^= 0x01  # break the signed asset's data hash
    tampered = tmp_path / "C-tampered.jpg"
    tampered.write_bytes(raw)
    result = inspect_c2pa(tampered)
    assert result["manifest_present"] is True
    assert result["validation_state"] == "Invalid"
    assert result["cryptographically_valid"] is False
    assert result["signer_trusted"] is None
    assert "assertion.dataHash.mismatch" in result["failure_codes"]
    # The raw declaration still exists, but is not usable evidence.
    assert result["ai_generated_declared"] is True
    assert result["verified_ai_declaration"] is False
    metadata = inspect_metadata(load_image_info(tampered))
    c2pa = metadata["fields"]["c2pa"]
    assert metadata["evidence"]["level"] == "none"
    assert metadata["evidence"]["ai_probability"] is None
    assert c2pa["trained_algorithmic_media_found"] is False
    assert any(item["code"] == "c2pa_validation_failed" for item in metadata["signals"])
    assert not any(item["code"] == "c2pa_ai_provenance" for item in metadata["signals"])
    assert "验证失败" in metadata["summary"]


def test_native_reader_no_manifest_and_offline_mode_do_not_claim_c2pa():
    result = inspect_c2pa(FIXTURES / "real" / "20260715165058.png")
    assert result["validator"]["available"] is True
    assert result["manifest_present"] is False
    assert result["validation_state"] is None
    assert result["active_manifest"] is None
    assert result["read_error"] is None
    assert "未发现" in result["note"]


def test_c2pa_content_credentials_render_in_html_and_cli_summary(tmp_path):
    settings = load_settings()
    report = scan_image(str(C2PA_DIR / "C.jpg"), settings, engine_ids=["metadata"])
    html = render_html_report(report, image_path=str(C2PA_DIR / "C.jpg"))
    assert "C2PA 内容凭证" in html
    assert "Content Credentials" in html
    assert "make_test_images/0.33.1 c2pa-rs/0.33.1" in html
    assert "创建" in html and "c2pa.created" in html
    assert "John Doe" in html and "algorithmicMedia" in html
    assert "未受信任" in html and "untrusted" in html
    assert "<script" not in html.lower()
    text = format_terminal_summary(report, color=False, verbose=False)
    assert "C2PA 内容凭证：Valid" in text
    assert "动作链：创建" in text
    assert "algorithmicMedia" in text
    # The native report is JSON-safe and carries validator metadata.
    encoded = json.dumps(report, ensure_ascii=False)
    assert "c2pa-python" in encoded and "signingCredential.untrusted" in encoded

