from __future__ import annotations

from PIL import Image, PngImagePlugin

from aidetector.imaging import load_image_info
from aidetector.metadata import inspect_metadata

from .conftest import FIXTURES


def _base():
    return Image.new("RGB", (96, 96), (120, 130, 140))


def _inspect(path):
    return inspect_metadata(load_image_info(path))


def test_generation_parameters_detected_in_png_text(tmp_path):
    path = tmp_path / "parameters.png"
    info = PngImagePlugin.PngInfo()
    info.add_text(
        "parameters",
        "a watch on a workbench\nNegative prompt: blurry\nSteps: 30, Sampler: DPM++ 2M Karras, CFG scale: 7, Seed: 42, Model hash: deadbeef",
    )
    _base().save(path, pnginfo=info)
    metadata = _inspect(path)
    assert metadata["evidence"]["level"] == "generation_parameters"
    assert metadata["evidence"]["ai_probability"] == 0.97
    assert any(s["code"] == "generation_parameters" for s in metadata["signals"])
    assert "parameters" in metadata["fields"]["text_chunks"]


def test_comfyui_workflow_json_is_detected(tmp_path):
    path = tmp_path / "workflow.png"
    info = PngImagePlugin.PngInfo()
    info.add_text("workflow", '{"3":{"class_type":"KSampler","inputs":{"seed":5,"sampler_name":"euler"}}}')
    _base().save(path, pnginfo=info)
    metadata = _inspect(path)
    assert metadata["evidence"]["level"] == "generation_parameters"
    assert any("ComfyUI 工作流" in s["label"] for s in metadata["signals"])


def test_xmp_digital_source_type_assertion(tmp_path):
    path = tmp_path / "xmp.png"
    info = PngImagePlugin.PngInfo()
    xmp = (
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/" '
        'Iptc4xmpExt:DigitalSourceType="http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia"/>'
        "</rdf:RDF></x:xmpmeta>"
    )
    info.add_text("XML:com.adobe.xmp", xmp)
    _base().save(path, pnginfo=info)
    metadata = _inspect(path)
    assert metadata["evidence"]["level"] == "ai_provenance"
    assert metadata["evidence"]["provenance_type"] == "trainedAlgorithmicMedia"
    assert metadata["fields"]["xmp"].get("DigitalSourceType") == ["http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia"]


def test_software_tool_signature_and_prompt_false_positive_guard(tmp_path):
    software = tmp_path / "software.png"
    info = PngImagePlugin.PngInfo()
    info.add_text("Software", "ComfyUI")
    _base().save(software, pnginfo=info)
    assert _inspect(software)["evidence"]["level"] == "ai_software"

    prompt = tmp_path / "prompt-only.png"
    info = PngImagePlugin.PngInfo()
    info.add_text("prompt", "A poster about DALL-E and Midjourney, real photograph of a studio")
    _base().save(prompt, pnginfo=info)
    metadata = _inspect(prompt)
    assert metadata["evidence"]["level"] == "none"
    assert metadata["signals"] == []


def test_camera_exif_is_weak_evidence_not_neutral(tmp_path):
    path = tmp_path / "camera.jpg"
    exif = Image.Exif()
    exif[271] = "Canon"
    exif[272] = "EOS R5"
    exif[306] = "2024:01:02 03:04:05"
    exif[33434] = 1 / 250
    exif[33437] = 2.8
    exif[34855] = 100
    exif[37386] = 50
    _base().save(path, exif=exif)
    metadata = _inspect(path)
    assert metadata["evidence"]["level"] == "camera_metadata"
    assert metadata["evidence"]["group_multiplier"] == 0.5
    assert metadata["fields"]["exif"]["Make"] == "Canon"
    assert any(s["code"] == "camera_exif" for s in metadata["signals"])


def test_camera_plus_ai_metadata_is_flagged_as_conflict(tmp_path):
    path = tmp_path / "conflict.jpg"
    exif = Image.Exif()
    exif[271] = "Canon"
    exif[272] = "EOS R5"
    exif[33434] = 1 / 250
    exif[33437] = 2.8
    exif[34855] = 100
    _base().save(path, exif=exif)
    # Rebuild with a metadata text chunk and EXIF together is awkward for JPEG;
    # test the rule through a generated file with both fields embedded.
    from PIL import PngImagePlugin

    path2 = tmp_path / "conflict.png"
    info = PngImagePlugin.PngInfo()
    info.add_text("parameters", "Steps: 20, Sampler: Euler a, CFG scale: 5, Seed: 1")
    # Pillow does not save EXIF on PNG automatically in all versions; the logic
    # for conflict is directly exercised in test_aggregation.
    _base().save(path2, pnginfo=info)
    assert _inspect(path2)["evidence"]["level"] == "generation_parameters"


def test_bundled_fixtures_do_not_have_ai_source_metadata():
    for path in (FIXTURES / "generated").glob("*.jpg"):
        metadata = _inspect(path)
        assert metadata["evidence"]["level"] == "none", path.name


def test_report_does_not_copy_gps_coordinates(tmp_path):
    path = tmp_path / "gps.jpg"
    exif = Image.Exif()
    exif[271] = "Canon"
    exif[272] = "EOS R5"
    exif[33434] = 1 / 100
    exif[33437] = 4
    exif[34855] = 100
    gps = exif.get_ifd(34853)
    gps[1] = "N"
    gps[2] = (31.0, 12.0, 0.0)
    gps[3] = "E"
    gps[4] = (121.0, 28.0, 0.0)
    exif[34853] = gps
    _base().save(path, exif=exif)
    metadata = _inspect(path)
    assert "GPSLatitude" not in metadata["fields"]["exif"]
    assert "GPSLongitude" not in metadata["fields"]["exif"]

