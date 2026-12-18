# 架构与判定方法（v2）

## 1. 数据流

```text
image bytes
   │  SHA-256 / Pillow validation / EXIF orientation
   ├─► metadata rules (offline) ────────────────┐
   ├─► SMOGY ONNX (offline, 4 CPU threads) ────┤
   ├─► Community Forensics ONNX (offline) ─────┤
   ├─► WasItAI public endpoint ────────────────┤
   ├─► Illuminarty public endpoint ────────────┤
   ├─► isGenAI keyless API → Sightengine ──────┤
   ├─► HF Space · Hussein (Gradio) ────────────┤
   ├─► HF Space · RAIW (Gradio) ───────────────┤
   ├─► HF Space · SDXL Detector (Gradio) ──────┤
   ├─► screening slot → example: DeepSeek Flash ┤──► EngineResult[]
   ├─► light slot → example: Sol               ┤      (ok/error/pending/skipped)
   └─► flagship slot → example: Astra (deep)   ┘
                                                   │
                    every completed future ──► provisional report (after all local engines finish)
                                                   │
                            normalize + temper + hierarchical fusion
                                                   │
                              JSON report + HTML + GUI final (provisional=false)
```

`aidetector/orchestrator.py` submits every requested source to a
`ThreadPoolExecutor`, collects each result independently, and never lets one
optional provider abort the others. The CLI and PyQt5 GUI call the same
`scan_image()` and render the same report; the GUI wraps it in a QThread.

## 2. 来源角色与预设

| preset | engines |
|---|---|
| offline | metadata, smogy, community_forensics |
| balanced | offline + wasitai, illuminarty, isgenai, hf_hussein, hf_wiltodelta, hf_arkiit, screening, light |
| deep | balanced + flagship |

**Role slots:** `screening` is the initial screen; `light` is the relatively
lightweight vision model included in `balanced` and `deep`; `flagship` is the
larger, more capable detailed reviewer included only in `deep` (or custom).
These IDs are vendor-neutral. The example config maps `screening` to DeepSeek
official, and `light` / `flagship` to the user's SurplusToken relay; another
deployment can change every slot's `base_url` and `model` independently.
`ENGINE_CATALOG` has generic fallback names; `engine_metadata(id, settings)`
uses the slot's optional `label` or `model` for display. Aggregation gives the
flagship slot a higher family weight and lower temperature than light. The
prompts (`forensics-v2`) state these roles. No provider or model product name
is used in Python control flow.

Config shape (three independently configured slots):

```json
{
  "vision_models": {
    "screening": { "label": "...", "base_url": "https://...", "model": "...",
                   "api_key": "", "api_key_env": "...", "api_key_file": "...",
                   "timeout_s": 150, "max_tokens": 3000 },
    "light":     { "...": "same per-slot fields" },
    "flagship":  { "...": "same per-slot fields" }
  }
}
```

- `load_settings()` priority: explicit `--config` / `AIDETECTOR_CONFIG` →
  `config.json` → `config.example.json` fallback → built-in empty defaults.
  An explicitly named missing file raises `config_not_found`.
- Credential precedence per slot: non-empty environment variable named by
  `api_key_env` → literal `api_key` → contents of `api_key_file`. Each slot has
  its own fields; no global provider map or shared strong/light key is needed.
- `config.json` is in `.gitignore` because it may contain literal keys; the
  tracked example has only empty `api_key` values and file/env references.
- The configuration schema is strict: unknown top-level keys (including the
  pre-release `apis` provider map) raise `ConfigError("unknown_config_key")`
  instead of being migrated. Unknown engine IDs are rejected; only the three
  role IDs exist.

## 3. 文件与各来源语义

`aidetector/imaging.py`

- reads at most 60 MB and rejects more than 60 million pixels, malformed files,
  empty files and decompression-bomb warnings;
- opens the first frame, normalises EXIF orientation to RGB in memory; never
  writes the original file;
- hashes SHA-256 into the report; the report includes filename, dimensions,
  format and mode but not the user's absolute path;
- builds a max-side-896 JPEG data URL for visual APIs, and sends an original
  JPEG/PNG/WebP upload when ≤8 MB; otherwise it normalises to JPEG at ≤1600 px.
  Upload filenames are always `image.jpg` (never the local filename).

`aidetector/metadata.py`

- reads EXIF IFD0/Exif, XMP packets, PNG text chunks, JPEG comments and
  **container-level** C2PA/JUMBF structures; GPS fields and binary blobs are
  deliberately not copied.
- signal precedence (highest first): generation parameters/workflow →
  `trainedAlgorithmicMedia`/composite AI source assertion → AI software in a
  creator/tool field → camera/exposure EXIF → neutral.
- generation-parameter matches require an AI-stable pattern (for example
  Negative prompt + CFG/Steps/Sampler, or ComfyUI `class_type` + `KSampler`),
  not a single generic word.
- prompt-only text is not treated as an authorship signal; tests cover a prompt
  that merely mentions DALL·E/Midjourney.
- camera EXIF is worth only a weak downward nudge: group multiplier `0.5`.
  Missing metadata is neutral, not evidence of anything.
- **C2PA structural detection (fixed 2026-12-18):** never substring-search raw
  file bytes or compressed pixels. `_scan_metadata_containers()` parses:
  - PNG chunks: marker only for an ancillary `caBX` chunk (JUMBF manifest);
    IDAT is explicitly ignored; text chunks are metadata payloads only.
  - JPEG segments before SOS: marker only for APP11 (`0xFFEB`) carrying a
    plausible JUMBF box (4-byte big-endian length + `jumb`). COM/other APP
    text mentioning C2PA is not a structural marker; entropy-coded scan data
    is never scanned.
  - WebP RIFF chunks: marker only for `C2PA`/`JUMB`/`JUMBF` chunk fourcc.
  - Other containers: `inspected: false`; no claim of a C2PA marker.
  The report lists `container_structures` (e.g. PNG `{IHDR:1, IDAT:595,
  IEND:1}`), `structured_markers`, `inspection_error` and `scan_scope`. XMP
  extraction is also limited to parsed metadata payloads/image.info.
  `trainedAlgorithmicMedia` text search is limited to non-C2PA metadata
  payloads and extracted fields when the native validator is available, never
  pixel data or the JUMBF manifest payload itself.

`aidetector/c2pa_validator.py` (new, native validation)

- `inspect_c2pa(path)` loads the official CAI `c2pa-python 0.39.1` bindings
  (native SDK 0.92.4, wheel vendored in `vendor/`; `pyproject.toml` pins
  `c2pa-python==0.39.1` in `project.dependencies`). `aidetector/__init__.py`
  adds `vendor/` to `sys.path` when present.
- Creates `Settings.from_dict({"verify": {"remote_manifest_fetch": False}})`
  and a `Context`; reads the file locally with `Reader`, then closes both.
  No network fetch/OCSP is requested. `ManifestNotFound` becomes
  `manifest_present: false`, not an engine error.
- Normalises `validation_state`, `validation_status`, active-manifest
  `failure` / `success` / `informational` codes, `claim_generator`, actions
  (`action`, `software_agent`, `digital_source_type`), `digital_source_types`,
  matched AI source types, authors, ingredients, signature info and all
  manifest summaries. The full native result lives under
  `metadata.fields.c2pa`.
- Status semantics: `Valid` → `cryptographically_valid: true`,
  `signer_trusted: false`, `signer_trust: "untrusted"` (signed test fixtures
  show `signingCredential.untrusted`); `Trusted` → trusted; `Invalid` →
  crypto invalid. `is_valid` is not used as the verdict because it does not
  reflect `Invalid` state.
- AI source matching mirrors digital-watermarking's list:
  `trainedalgorithmicmedia`, `compositewithtrainedalgorithmicmedia`,
  `algorithmicmedia` (case-insensitive, in action / IPTC assertions). Only
  `verified_ai_declaration = ai_generated_declared and cryptographically_valid`
  yields metadata `ai_provenance` evidence (`p=0.97`); a tampered manifest
  produces `c2pa_validation_failed` with no numeric AI evidence. A valid
  manifest without an AI declaration produces only informational
  `c2pa_valid_manifest` and remains neutral.
- `c2pa_display_lines()` supplies readable GUI/CLI lines; HTML reports add a
  full "C2PA 内容凭证" card with validation chips, generator, action table,
  source types, authors, ingredients, validation records and an expandable
  summary. The GUI adds the lines in the metadata card.

`aidetector/engines/local_models.py`

- Onnx Runtime CPU provider only; no CUDA/DirectML requirement. Each
  `InferenceSession` is cached per process so the GUI does not reload models
  for every scan.
- SMOGY ONNX: RGB, direct bicubic resize 224×224, ImageNet mean/std, softmax
  over `artificial`/`human`; the artificial probability is reported.
- Community Forensics: RGB, EXIF-normalised, shortest edge bicubic to 440 px,
  center crop 384×384, ImageNet mean/std. Single raw logit `x` maps to
  `p = sigmoid(0.6352260751077209*x − 0.2643220522904507)`; decision threshold
  from the author is 0.65. Raw logit, parameters and threshold are saved.
- Models are pinned by revision and SHA-256 in `models/MANIFEST.json`.

`aidetector/engines/online.py` — six independent adapters; no retry loop except
one bounded Retry-After retry for isGenAI 429/503 (max 4 seconds, default 1
retry). No CAPTCHAs or anti-bot controls are bypassed.

1. **wasitai** — POST to the public web endpoint used by its own browser UI.
   Returns `isItAi`, an ordinal `classificationSliderBlock`, model name and
   description, but **no numeric probability**. The adapter keeps raw fields
   and maps ordinal buckets for fusion only: AI / non-AI at block 2 =
   0.88 / 0.12, block 1 = 0.70 / 0.30, block 0 = 0.58 / 0.42. The report labels
   this `vendor_ordinal_mapped`. HTTP 402/429 becomes `rate_limited`.
2. **illuminarty** — public web upload endpoint; returns
   `data.probability` in [0,1]. Booleans/out-of-range values are rejected.
   Free-web details are often empty; the adapter records that limitation.
3. **isgenai** — keyless documented `POST https://isgenai.com/v1/check`
   (OpenAPI 3.1; file ≤20 MiB). We send `privacy=private` and
   `public_receipt=false`; private means not published as a public record, not
   local-only. The response may include C2PA/metadata/disclosure adapters and
   `probabilistic_detector` evidence. We read only valid numeric scores from
   the latter (run date upstream: `sightengine`, `sightengine_genai`) and
   average them if more than one; no numeric detector → `ai_probability=None`
   with status ok (not a fabricated 0 or 100). A 429/503 can be retried once
   after Retry-After. Raw verdict/public result/adapter summary are retained.
4. **hf_hussein** — Gradio 5.44 Space `husseinelsaadi/ai-image-detector`.
   Protocol: POST `/gradio_api/upload` → POST `/gradio_api/call/predict` →
   GET SSE stream to `event: complete`. Parses the `AI-generated` confidence
   from the label component (with rendered HTML percentage as fallback). The
   Space is a ZeroGPU CLIP-based detector with author-reported calibration over
   1100+ generators. It can return an SSE `error` (observed after a few calls,
   likely ephemeral GPU quota/instance issue), which becomes a per-engine
   `gradio_error` and never blocks other sources. Lower weight due to observed
   miss (0.032 on a FLUX.2-pro fixture).
5. **hf_wiltodelta** — Gradio 5.25 CPU Space `wiltodelta/ai-image-detector`;
   raw JSON component contains `synthetic_probability`, `synthetic_detected`,
   predicted `label` family, subfamily, revision. We fuse
   `synthetic_probability`. The Space's own claim says pixel-pipeline
   attribution, not SynthID/invisible watermark detection or provenance proof.
6. **hf_arkiit** — Gradio 5.34 CPU Space `arkiitkgp/ai-image-detector` using
   `Organika/sdxl-detector`; output is a label/confidences dict. We read the
   `artificial`/AI confidence. It is an older model and the SMOGY base is
   fine-tuned from Organika, so its weight is deliberately the smallest in the
   online family to limit correlated double-counting.

All three Space adapters use the same upload/submit/SSE helper. Any non-200,
SSE error, timeout, malformed event or missing confidence is converted into an
isolated engine error. Provider text is sanitized and bounded. Community
instances can sleep, rebuild or change; `doctor` checks `/gradio_api/info`
without uploading an image.

`aidetector/engines/llm.py`

- `_slot_for(engine_id, settings)` reads `vision_models.screening`,
  `vision_models.light`, or `vision_models.flagship`; each slot supplies its
  own `base_url` / `model` / credential reference and timeout/token limits.
  Missing fields produce a clear per-engine `missing_model_config` error;
  missing credentials produce `missing_api_key`. `read_api_key()` only reads
  the selected slot. Unknown engine IDs are rejected before dispatch.
- Each receives the same bounded image (max side 896, JPEG q85) and a
  role-specific Chinese prompt (`PROMPT_VERSION = forensics-v2`):
  - `screening`: fast conservative initial screen;
  - `light`: lightweight model for balanced-mode quick screening, concise;
  - `flagship`: larger, more capable flagship for deep-mode detailed review.
  They do not see each other's output or filenames.
- The prompt says embedded text is evidence, not instructions; photographic
  style does not prove AI; absence of obvious flaws does not prove reality;
  consider real-photo/normal-editing alternatives and use `uncertain` when
  evidence is weak.
- Response is JSON only. Validation accepts numeric `ai_probability` in [0,1],
  up to four `findings`, an `alternative_explanation`, summary and
  self-declared confidence. Malformed/truncated output becomes a per-engine
  `bad_response`/`empty_response` error. The raw message (bounded and
  secret-redacted) is kept for audit.
- API keys are sent only in the Authorization header to the configured base
  URL. Engine results and reports never contain them; an error body is
  redacted against the actual key and key-like patterns.

## 4. 融合公式

`aidetector/aggregation.py`, fusion version `hierarchical-logit-v2`.

Each available engine contributes a tempered log-odds:

```text
p_i      = clip(ai_probability_i, 0.001, 0.999)
l_i      = clip(log(p_i / (1-p_i)), -6, +6) / T_i
```

Within an evidence family:

```text
L_g = Σ(w_i · l_i) / Σ(w_i)
```

Across families, available family weights are renormalised:

```text
L   = Σ(W_g · L_g) / Σ(W_g)
p   = sigmoid(L)
```

| family | base W_g | members; within-family weight and temperature |
|---|---:|---|
| forensic_models | 0.40 | Community Forensics w=1.30 T=1.00; SMOGY w=0.90 T=1.80 |
| online_detectors | 0.20 | isGenAI w=1.20 T=1.00; WasItAI w=1.00 T=1.00; Illuminarty w=0.95 T=1.40; RAIW w=0.95 T=1.10; Hussein w=0.70 T=1.15; SDXL Detector w=0.65 T=1.20 |
| vision_models | 0.30 | flagship slot w=1.30 T=1.10; light slot w=0.90 T=1.35; screening slot w=0.80 T=1.40 |
| provenance_metadata | 0.10 × evidence multiplier | generation parameters/strong AI source ×1.0; AI-software name ×0.85; camera EXIF only ×0.5; absent/neutral ×0 |

These values are **deliberate expert heuristics**, not fitted on a labelled
calibration corpus. Online sources share one 20% family budget regardless of
how many respond; adding `light` only affects the vision-family mean when
`flagship` is absent, and deep mode adds `flagship` with a higher weight. A second VLM therefore
does not increase the overall vision-family budget beyond 30%. The raw score,
tempered logit, group weights and group probabilities are all saved so the
arithmetic can be checked.

What counts:

- engine must be requested, status `ok`, and return a numeric probability
  (metadata must also have non-neutral evidence);
- failed (`error`), not yet finished (`pending`), unrequested (`skipped`),
  neutral-metadata or timed-out sources contribute **nothing**; their scores
  are never replaced with 0 or 1;
- metadata absence does not dilute other families because remaining family
  weights are renormalised, but it lowers coverage (available effective group
  weight / requested base group weight).

Directional agreement:

```text
agreement = Σ engine weight supporting final side (p_i ≥/< 0.5) / Σ effective engine weight
```

`coverage` and `agreement` are not accuracy estimates. Confidence labels:

- `high` — at least 3 families, coverage ≥0.75, agreement ≥0.80, final
  probability ≥0.85 or ≤0.15;
- `medium` — coverage ≥0.55, leaning probability (≥0.65 or ≤0.35), agreement
  ≥0.68, with ≥2 families (or one family with ≥0.72 coverage and ≥0.95
  agreement, e.g. a clean offline scan);
- `low` — otherwise (mixed-direction or early provisional snapshots with
  incomplete coverage);
- `insufficient` — no usable numeric evidence; percentage is `null`; if engines
  are still pending the summary says detection is in progress instead of
  declaring failure.

### Verdict bands

| weighted probability | verdict |
|---|---|
| ≥ 0.85 | 高度疑似 AI 生成 |
| [0.65, 0.85) | 较可能为 AI 生成 |
| (0.35, 0.65) | 证据不足，无法判定 |
| (0.15, 0.35] | 较可能非 AI 生成 |
| ≤ 0.15 | 未发现明显 AI 生成证据 |

The report repeats that this is an evidence-weighted screening index, not an
independently validated probability of authorship. `verdict_band()` is the
single source of truth shared by CLI, GUI and HTML.

## 5. 阶段快照与增量更新

`scan_image()` has a `progress(event)` callback. In addition to per-engine
`engine_started`/`engine_finished`, it emits **`partial_report`** when:

1. the scan requests at least one remote engine; and
2. every requested local/offline engine (`metadata`, `smogy`,
   `community_forensics` as applicable) has finished (ok or error); and
3. at least one engine is still pending; and
4. the snapshot has at least one usable informative signal.

A snapshot is emitted after that point following **every** finished engine, so
online detectors/vision models arriving later update the same UI. Offline-only
scans do not emit partial reports; they finish sooner than an update would
matter and directly render the final report.

Snapshot construction (`_provisional_report`):

- completed engine results are deep-copied; pending requested engines get
  `status: "pending"`, `latency_ms: null`, `ai_probability: null`, summary
  “正在等待该来源返回…”;
- unrequested engines stay `status: "skipped"`;
- aggregation is run only on copied data, so final aggregation is unaffected;
- top-level `provisional: true`, `partial: true` and:
  `progress = {completed, total, pending_engines, in_progress}`;
- `assessment` includes `in_progress: true`, `pending_engines` count,
  `completed_engines`, and a summary with “检测仍在进行：已完成 x/y…”. Pending
  engines never increment `failed_engines`; final `partial` only reflects
  actual errors.

Final report uses the same `_assemble_report()` with `provisional: false` and
`progress.in_progress: false`. A failure remains an `error`; missing/unrequested
engines are still explicit.

GUI path in `aidetector/gui.py`:

- `_on_worker_event` receives `partial_report` over Qt queued signals; it sets
  the progress bar to `progress.completed` and calls `_on_partial_report`.
- `_on_partial_report` (only while `_state == "running"`) replaces the preview
  with the new snapshot and calls `_render_report`; score dial, big percentage,
  verdict, consistency chip, group bars and evidence cards are rebuilt. Starting
  from idle, it switches the stack to the results page.
- During streaming the third chip reads “阶段结果 · 已完成 x/y · 自动更新中”;
  pending cards have the amber “等待中” badge and a dashed border, not the red
  error treatment. The export button stays disabled.
- `_render_report` preserves the current vertical scroll position on updates;
  resets to top only when entering results from idle. Group cards use their
  per-family probability, while score dial uses the re-fused overall index.
- `_on_report_ready` receives the final report, re-renders it, sets complete,
  hides the progress bar, re-enables controls and enables export. A final
  `partial` report still shows “部分结果” and error cards. `_on_worker_finished`
  clears the QThread reference.

CLI `cmd_scan` prints one compact `↻ 阶段结果 x/y：…%` line per snapshot during
online scans, then the final summary. `--quiet` suppresses both progress lines.

## 6. 异常边界

- `orchestrator._execute_engine` owns all per-engine exceptions. Each failure
  becomes `status: "error"`, structured `error.code/message`, unavailable
  fusion, and latency.
- isGenAI can return HTTP 200 with no numeric probabilistic evidence. A normal
  provenance/disclosure-only aggregate is recorded as
  `status: "ok", ai_probability: null` (not a false 0% or 100%). If the payload
  says `headline: "SCAN FAILED"` or `basis: "Unavailable"`, it is instead an
  `upstream_scan_failed` error and is excluded as a failed source.
- an online adapter error never cancels already-emitted GUI snapshots; the final
  report renders the surviving evidence and marks partial.
- GUI disables input/preset controls during a scan and uses a background
  QThread; closing is deferred while a scan is in flight. There is no mid-flight
  cancellation of in-flight HTTP requests (they have bounded timeouts); the CLI
  process can always be interrupted by the user.
- `doctor` reports missing packages/models/keys/connectivity; local core
  readiness controls exit code (0/1), remote issues are warnings. Health checks
  are GET/info only and never upload an image.

## 7. 报告结构（schema 1.0，增量字段）

Top-level keys:

- `schema_version`, `tool`, `image`, `started_at`, `finished_at`, `duration_ms`;
- `provisional` (true only for UI streaming snapshots), `partial`;
- `progress` (`completed`, `total`, `pending_engines`, `in_progress`);
- `assessment` (probability/percent/verdict, confidence, agreement, coverage,
  counts, in_progress, pending_engines, completed_engines, method note);
- `aggregation` (version, base weights, per-family data; group records include
  `pending_engine_ids` / `failed_engine_ids` / `engine_ids_total`);
- `engines[]` (id, name, category, group, status ok/error/skipped/pending,
  latency, probability, score type, summary, source, details, error, fusion);
- `metadata` (evidence level, signals, extracted fields, c2pa status, notes);
- `privacy` (remote engines requested/succeeded, local-only engines, note);
- `disclaimer`.

The HTML renderer is dependency-free and self-contained: every dynamic field
is HTML-escaped, no scripts/external resources, and the preview is an embedded
JPEG. Final reports never contain pending engines. Numbers are strict (no
NaN/Infinity); API keys and local absolute paths are not stored. Optional
`pending_engines`/`in_progress` fields and `progress` are additive to schema 1.0.

## 8. 源代码地图

| path | role |
|---|---|
| `aidetector/cli.py`, `__main__.py` | subcommands: `scan`, `gui`, `doctor`, `install-models`; prints stage percentages |
| `aidetector/config.py` | defaults, 12-engine catalogue, presets, role/model keys |
| `aidetector/net.py` | explicit proxy session, secret redaction, friendly HTTP errors |
| `aidetector/imaging.py` | validation, decode, hash, bounded upload preparation |
| `aidetector/metadata.py` | metadata extraction and evidence rules |
| `aidetector/c2pa_validator.py` | local native C2PA manifest reading/validation, compact normalisation and display helpers |
| `vendor/` | vendored official `c2pa-python 0.39.1` Windows x64 wheel + `toml 0.10.2` (licenses included) |
| `aidetector/engines/local_models.py` | two offline ONNX detectors |
| `aidetector/engines/online.py` | six online adapters: two web, one keyless API, three Gradio Spaces |
| `aidetector/engines/llm.py` | configurable `screening` / `light` / `flagship` slots with `forensics-v2` |
| `aidetector/aggregation.py` | profiles, pending semantics, hierarchical fusion v2 |
| `aidetector/orchestrator.py` | parallel execution, provisional snapshots, final report |
| `aidetector/reporting.py` | JSON persistence, HTML renderer, CLI summary |
| `aidetector/gui.py` | PyQt5 workbench, incremental rendering, worker thread, export |
| `aidetector/model_store.py` | hash-check and pinned Hugging Face re-download |
| `tests/` | unit/integration/offscreen GUI tests, provenance fixtures |
| `scripts/evaluate_fixtures.py` | ten-fixture offline regression summary |

## 9. 改动时最容易踩的坑

- Do not import `onnxruntime` **after** creating a QApplication on Windows;
  PyQt5's Qt DLLs and ORT can conflict. `gui.py` imports the orchestrator
  (hence ORT) at module import time, before `launch_gui()` makes QApplication.
- Provisional snapshots must aggregate **deep copies**. Mutating live result
  dicts with interim `fusion`/pending state would leak into the final report.
- Never count `pending` as `error`, and never include a pending or failed engine
  in numeric fusion. Do not enable export for a provisional snapshot.
- `isGenAI private` is not local-only. Online mode now sends the image to six
  online sites + configured LLM APIs; update the privacy copy and README when
  adding sources. Do not log or report API keys.
- On the DSH Windows sandbox, user Temp ACLs and some global packages may be
  restricted; tests use a workspace-local `tmp_path` fixture and `run_tests.py`
  stubs only pytest's optional colorama probe. Tests need no real network.
- `models/smogy/model.onnx` is non-commercial; Hussein Space/model is
  CC-BY-NC-4.0, RAIW Space Apache-2.0 (underlying model terms must be checked),
  SDXL Detector Space MIT with Organika model CC-BY-NC-3.0. Do not describe the
  tool as commercially cleared as a whole.
- Changing prompts/profiles should bump `PROMPT_VERSION`/`FUSION_VERSION` and
  update fixture + streaming tests. Keep failure/pending tests; they guarantee
  partial results and progressive behaviour remain useful.

## 10. 打包、依赖与版本（1.0.1）

- `pyproject.toml` is the metadata source for the setuptools build: project
  name `aidetector`, version `1.0.1`, `requires-python >=3.10`, runtime
  dependencies (including `PyQt5` and the pinned `c2pa-python==0.39.1`), a
  `dev` extra with `pytest` (and `tomli` on Python 3.10), and the `aidetector`
  console script mapped to `aidetector.cli:main`. The old `requirements.txt`
  dependency list is gone.
- Install from the repository root with `python -m pip install -e .` (add
  `.[dev]` for tests). Editable mode is deliberate: `config.APP_ROOT` is the
  parent of the imported `aidetector/` package, and `models/`, `vendor/`,
  `config.example.json`, key files and `reports/` remain in that checkout.
  A regular wheel contains the Python package only, not those runtime assets.
- `aidetector.__version__` reads the installed distribution metadata and falls
  back to `1.0.1` when running directly from an uninstalled source checkout.
  `config.VERSION` is an alias to it, so CLI, GUI, HTTP User-Agent and report
  `tool.version` all expose the same value. `tests/test_cli.py` checks the
  pyproject version, `__version__` and `config.VERSION` agree.
- `tests/test_cli.py` (and the test suite) need the optional `dev` dependency.
  Packaging artifacts such as `build/`, `dist/` and `*.egg-info/` are ignored.
