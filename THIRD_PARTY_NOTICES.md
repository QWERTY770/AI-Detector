# Third-party notices

AIDetector is a local integration layer. It does not claim ownership of the
models, websites, APIs, or fixtures listed below.

## Local model weights

### SMOGY AI-image detector (ONNX)

- Source: <https://huggingface.co/onnx-community/SMOGY-Ai-images-detector-ONNX>
- Base model: <https://huggingface.co/Smogy/SMOGY-Ai-images-detector>
- Pinned revision: `3c65d8c3464715af0ae7bcd776740935a7d6217d`
- License: **CC BY-NC 4.0** (non-commercial). The base model card states that
  its dataset contains scraped images and that the model should be considered
  non-commercial only.
- Local files: `models/smogy/` (README and configuration copied from the source).

### Community Forensics low-quality detector (2026-08)

- Source: <https://huggingface.co/Thermostatic/community-forensics-low-quality-detector-2026-08>
- Upstream line: `OwensLab/commfor-model-384` → `Thermostatic/community-forensics-frontier-detector-2026-08` → this low-quality continuation. It is a community fine-tune, **not an official OwensLab release**.
- Pinned revision: `6fca3e7f4365363ee5c0fdb1a17d73917d54413d`
- License: MIT, as declared in the model's `config.json`; README is copied at
  `models/community_forensics/README.md`.

The full SHA-256 values and download URLs are in `models/MANIFEST.json`.

## Online services and APIs (not redistributed)

- **WasItAI** — <https://wasitai.com/>. A public web upload endpoint used by
  its own browser client. Its web response returns a direction and an ordinal
  confidence block, not a calibrated probability. Service availability and
  guest limits can change; a guest-quota exhaustion response was observed in
  live testing. The adapter does not bypass access controls or CAPTCHAs.
- **Illuminarty** — <https://illuminarty.ai/> and
  <https://app.illuminarty.ai/>. Public web analysis endpoint used by the free
  web client; the public response returned only a probability. API access for
  programmatic use may require a paid plan; this project uses the public web
  upload flow and degrades if it changes.
- **isGenAI** — <https://isgenai.com/>; keyless public checker API documented
  at <https://isgenai.com/openapi.json> (`POST /v1/check`). We set
  `privacy=private` and `public_receipt=false`. This means private checks are
  not published to its public result records; the image is still uploaded to
  isGenAI and may be sent to configured detector providers. In live testing
  the numeric evidence came from **Sightengine** (`sightengine_genai`). Their
  terms, quotas and upstream providers can change.
- **Hugging Face Space · Hussein Elsaadi AI Image Detector** —
  <https://huggingface.co/spaces/husseinelsaadi/ai-image-detector>. Community
  Gradio Space using a CLIP-based, author-reported calibrated detector; the
  Space/model paperwork is CC-BY-NC-4.0 (non-commercial). No copy of its
  weights is redistributed here; only the online API is called.
- **Hugging Face Space · RAIW Source Classify** —
  <https://huggingface.co/spaces/wiltodelta/ai-image-detector>, Space card
  declares Apache-2.0; model `wiltodelta/raiw-source-classify`. Community
  CPU Gradio Space; online API only, no weight redistribution.
- **Hugging Face Space · SDXL Detector (Arkiit)** —
  <https://huggingface.co/spaces/arkiitkgp/ai-image-detector>. Space card says
  MIT; it runs the third-party `Organika/sdxl-detector` model, whose model
  card is CC-BY-NC-3.0 (non-commercial). Online API only.
- **DeepSeek API** — <https://api.deepseek.com/v1>; the user's key is used with
  `deepseek-flash` for initial visual screening.
- **SurplusToken** — <https://surplustoken.com/v1/>; in the example config it
  is only the endpoint backing the `flagship` slot with `gpt-6.3-astra`
  (larger/more capable; deep-mode detailed review only) and the `light` slot
  with `gpt-6.2-sol` (lighter visual screening used in balanced and deep).
  The relay provider is not baked into application code: each
  `vision_models.<screening|light|flagship>` slot independently configures
  `base_url`, `model`, and its credential reference. Model identifiers and
  availability can change and are configurable.
Online providers' terms, retention, pricing and quotas are governed by those
providers. Images are only sent when an online mode or online engine is
explicitly selected.

## Test fixtures

`tests/fixtures/provenance.json` records source, generator, license/author
metadata for each bundled test image. In brief:

- Five synthetic images come from
  <https://huggingface.co/datasets/Thermostatic/frontier-synthetic-images-2026>
  (dataset viewer assets). Generators: FLUX.2-pro, FLUX.2_max, GPT-Image-1,
  GPT-Image-1.5, GLM-Image. Their original source repos/licenses are recorded in
  the provenance file (for example Qwen-Image-Bench, Apache-2.0).
- `alps.jpg` is the Wikimedia Commons featured picture “Fronalpstock big.jpg”
  by Hannes Röst, CC BY-SA 3.0, via Special:FilePath.
- Four other real-image fixtures are from Lorem Picsum's Unsplash-derived
  catalog (IDs 1025, 1062, 1039 and 64); photographer names are recorded in
  `tests/fixtures/provenance.json`.
- `tests/fixtures/c2pa/C.jpg` and `CA.jpg` are the two sample images linked by
  <https://unstone.github.io/digital-watermarking/pages/c2pa/>, fetched from
  the upstream c2pa-rs fixture directory
  <https://github.com/contentauth/c2pa-rs/tree/main/sdk/tests/fixtures>.
  They are `make_test_images` signed fixtures whose test signing certificate is
  not trusted by default; used only to test Content Credential reading and
  validation. Their SHA-256 values and roles are recorded in
  `tests/fixtures/provenance.json`.
- `tests/fixtures/real/20260715165058.png` was supplied by the user for the
  C2PA false-positive investigation; used as a no-manifest regression fixture.

These files are included only as small development/regression fixtures. Their
source labels are not an independent authenticity certificate.

## Python libraries

### Bundled in `vendor/`

- **c2pa-python 0.39.1** — official Content Authenticity Initiative Python
  bindings and native library (SDK 0.92.4), <https://github.com/contentauth/c2pa-python>.
  License: **MIT OR Apache-2.0**. Distributed as the Windows x64 wheel
  `c2pa_python-0.39.1-py3-none-win_amd64.whl`; the wheel metadata records
  `MIT OR Apache-2.0`, and both upstream license texts are retained in
  `vendor/licenses/c2pa-python-LICENSE-MIT.txt` and
  `vendor/licenses/c2pa-python-LICENSE-APACHE.txt`.
- **toml 0.10.2** — <https://github.com/uiri/toml>; License: **MIT**. Vendored
  from the universal wheel; license is retained in
  `vendor/toml-0.10.2.dist-info/LICENSE` and
  `vendor/licenses/toml-LICENSE.txt`.

Both constraints are declared in `pyproject.toml` under `project.dependencies`
(`c2pa-python==0.39.1`, `toml>=0.10.2`); the vendored copies let offline C2PA
validation run without changing the machine's Python environment.

### Declared in `pyproject.toml`

Requests, Pillow, NumPy, ONNX Runtime, and PyQt5 are runtime dependencies in
`project.dependencies`; pytest (plus `tomli` on Python 3.10) is in the optional
`dev` extra. The vendored c2pa-python also imports `cryptography`, `certifi`,
`requests` and `toml`. They remain under their own licenses. No
PyTorch/Transformers dependency is needed to run the tool.

## Research references

- ONNX Runtime and Hugging Face model hosting were used for model distribution.
- IPTC Digital Source Type vocabulary (`trainedAlgorithmicMedia`):
  <https://cv.iptc.org/newscodes/digitalsourcetype/>.
- C2PA specification: <https://c2pa.org/>. AIDetector uses the official
  c2pa-python library for local manifest reading and signature/content-hash
  validation; see `docs/ARCHITECTURE.md` for the distinction between Valid,
  Trusted and Invalid.
- C2PA reader/research reference and sample page:
  <https://github.com/unStone/digital-watermarking> and
  <https://unstone.github.io/digital-watermarking/pages/c2pa/>.
