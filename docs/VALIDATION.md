# 验证记录（v4，2026-12-18 更新）

验证环境：Windows 11（10.0.26300），Python 3.13.14，14 个逻辑 CPU、32 GiB 物理内存；无需 GPU。网络经本机 `127.0.0.1:7897` 代理。

> 夹具结果仅用于回归验证，不代表真实世界准确率。v4 重点：① 配置只保留发布用的三插槽 schema，不再接受旧的 `apis` 格式或旧引擎 ID；② 集成官方 `c2pa-python` 本地验证器，读取真实 Content Credentials 并验证签名/内容哈希；③ 无效/篡改凭证不进入 AI 证据，HTML/CLI/GUI 展示可读凭证；④ 回归原 C2PA 误报图。

## 1. 自动化测试

命令：`python run_tests.py`

最终结果：**91 passed**，耗时 **26.61 秒**（2026-12-18）。测试不发起真实在线扫描；在线/Gradio/API 用 mock、解析器测试或本地真实 ONNX 推理；C2PA 样本和篡改验证走真实的本地原生 SDK。

覆盖重点：

- 原有：图像校验、EXIF 方向、元数据规则、本地模型真实推理、在线解析器、阶段快照融合、密钥脱敏、失败降级、HTML 安全、CLI、GUI 导出。
- **新配置（严格、无旧格式兼容）**：示例只有 `vision_models.{screening,light,flagship}`；三插槽分别用不同 `base_url` / `model` / Key，验证 screening 字面量 `api_key`、light `api_key_file`、flagship `api_key_env` 环境变量，请求 URL、模型 ID 与 `Authorization` 不串用；env → literal → file 优先级；缺字段/缺 Key 给 `missing_model_config` / `missing_api_key`；显式缺失配置文件报 `config_not_found`；旧版 `apis` 顶层键直接 `unknown_config_key`，不迁移；旧引擎名 `deepseek/sol/astra` 作为未知引擎拒绝；示例配置标签只影响显示。
- **C2PA 原生验证（新增 7 项 `tests/test_c2pa_validator.py`）**：读取 C.jpg 的清单、生成器、作者、动作、数字源类型与验证码；读取 CA.jpg 的编辑动作链与 A.jpg 素材且不误判 AI；两种真实样本写入元数据证据的差异；篡改 1 字节后 `Invalid`、`assertion.dataHash.mismatch`、不产生 AI 证据；无清单原图不声称 C2PA，且 `remote_manifest_fetch=false`；HTML 含可读 C2PA 卡片、动作中文标签、来源类型和无脚本检查；终端摘要含验证状态/动作链/数字源类型；报告可 JSON 序列化。
- **C2PA 结构解析（7 项）**：原图 `IDAT` 中偶然的 `C2pA` 不被当成标记；合成 PNG `caBX` JUMBF、JPEG APP11 JUMBF、WebP `C2PA` 结构识别；JPEG COM/PNG 文本仅提及 C2PA/JUMBF 不算标记；损坏 PNG 不会变成标记。
- **角色/阶段**：`balanced` 含 `light` 不含 `flagship`，`deep` 两者都含；`flagship` 权重更高、温度更低；`forensics-v2` 提示词角色对应；阻塞模拟慢模型时 `partial_report` 先发出、`pending` 不计失败、最终刷新；GUI 后台线程阶段表盘、等待卡片与最终导出启用。

## 2. C2PA 原生验证器实测

库：官方 Content Authenticity Initiative `c2pa-python 0.39.1`，原生 SDK 0.92.4；MIT OR Apache-2.0。Windows x64 wheel（8.74 MiB）+ `toml 0.10.2` MIT 解包到 `vendor/`，约 **23.93 MiB**。`aidetector/__init__.py` 在存在时把 `vendor/` 放上 `sys.path`；`pyproject.toml` 的 `project.dependencies` 也固定 `c2pa-python==0.39.1`（以及 `toml>=0.10.2`）。`Settings` 显式设置 `verify.remote_manifest_fetch=false` 并用 `Context`/`Reader` 本地读取后关闭；`ManifestNotFound` 视为无清单而非错误。未新装 cryptography/requests/certifi（本机已有）。

样本来自 digital-watermarking C2PA 页面的两张 c2pa-rs fixtures（`tests/fixtures/c2pa/C.jpg` SHA-256 `a2d14755db55de67a47c04090340d8266e892367be4104a45626d7a6fa6e9ffd`，`CA.jpg` SHA-256 `e71bff58fc57640803e6e65f7534e2fb0c2f99018c85276cc14b30f04427cc76`）：

| 检查 | C.jpg（生成） | CA.jpg（编辑） | C.jpg 改 1 字节 | 原误报图 20260715165058.png |
|---|---|---|---|---|
| `manifest_present` | true | true | true | false |
| `validation_state` | `Valid` | `Valid` | **`Invalid`** | null |
| `cryptographically_valid` | true | true | **false** | null |
| `signer_trusted` / `signer_trust` | false / untrusted | false / untrusted | null / unknown | null / unknown |
| 验证记录 | `signingCredential.untrusted`；含 `claimSignature.validated`、`assertion.dataHash.match` 成功码 | 同上，另有合规哈希匹配 | 含 `assertion.dataHash.mismatch` | 无清单 |
| active manifest 动作 | `c2pa.created`，Make Test Images 0.33.1 | `c2pa.opened` → `c2pa.color_adjustments` | 同左（声明仍在，但不可信） | — |
| 数字源类型 / AI 声明 | `algorithmicMedia` / true | 没有 / false | 原始声明 true；`verified_ai_declaration=false` | — |
| 生成器 / 作者 / 素材 | make_test_images/0.33.1 c2pa-rs/0.33.1；John Doe | 同左；A.jpg `parentOf` | 同左 | — |
| 元数据证据 | `ai_provenance`，p=0.97，`c2pa_ai_provenance` | `none`，`c2pa_valid_manifest` 仅 info | **`none`**，`c2pa_validation_failed` | `none`，无 C2PA signal |
| 单来源元数据报告 | 97%「高度疑似 AI 生成」（仅元数据引擎样本） | 无数值概率，证据不足 | 中性 | 旧图全链路复扫见 §4 |

说明：c2pa-rs 测试签名证书未被当前默认信任锚认可，因此状态是 `Valid` 而不是 `Trusted`。报告同时显示 `cryptographically_valid:true` 与 `signer_trusted:false`，不会把密码学有效伪装成签发者身份可信。原生库的 `is_valid` 属性对篡改样本仍为 true（只表示 reader 可构造），因此本项目不采用它做结论，改用 `get_validation_state()` 和验证成功/失败码。

可读产物：

- [reports/c2pa-sample-ai.html](../reports/c2pa-sample-ai.html) / [JSON](../reports/c2pa-sample-ai.json)：真实 C.jpg 仅元数据引擎报告，含验证状态、动作链“创建”、algorithmicMedia、作者、生成器与验证码。
- [reports/c2pa-sample-edited.html](../reports/c2pa-sample-edited.html) / [JSON](../reports/c2pa-sample-edited.json)：真实 CA.jpg 仅元数据引擎报告，显示“打开已有文件 → 调色”、A.jpg 与“未声明 AI”；不产生数值型 AI 概率。
- 篡改样本只写入测试临时目录、随测试清理，不进入发布报告。

AI 来源匹配规则与 digital-watermarking 一致：`trainedalgorithmicmedia`、`compositewithtrainedalgorithmicmedia`、`algorithmicmedia`（大小写不敏感，读取动作与 IPTC 断言）。只有密码学有效的清单中声明 AI 才触发 `c2pa_ai_provenance`；验证失败的清单不抬高 AI 分数。

## 3. 原误报图根因与复核

对象：用户提供的原图 `tests/fixtures/real/20260715165058.png`，4,877,299 字节，SHA-256 `7ef4165979d5cee18447e9d1003c3f95c5433cfe7221d58298973653d35a810c`。

| 检查 | 结果 |
|---|---|
| 旧逻辑 | 全文件小写子串搜索；在偏移 **2,583,549**（0 起）命中 `C2pA`，位于第 **315** 个 `IDAT` 块内偏移 7,452，是 zlib 压缩像素数据随机巧合 |
| PNG 结构 | 597 个合法块：`IHDR × 1`、`IDAT × 595`、`IEND × 1`；CRC 正确、IEND 后无尾随；无任何 `caBX`/`tEXt`/`iTXt`/`zTXt`/`eXIf` 块；解压后的扫描线也无 `c2pa`/`jumb` 字节串 |
| isGenAI 专用 C2PA 检查器（外部复核） | `status: NO_C2PA_MANIFEST`、`c2pa.detected:false`、`embedded:false`、`cryptographic_validation:NOT_PRESENT`（`reports/20260715165058-c2pa-inspect.json`）；其 `/v1/check` 的 `local_c2pa` 同样 `NO_C2PA_MANIFEST` |
| 修复后本工具（原生验证器） | `validator.available:true`、`validator.name:"c2pa-python"`、`manifest_present:false`、`marker_present:false`、`validation_state:null`、`active_manifest:null`、`signals:[]`、摘要“未发现结构化 C2PA/JUMBF 标记” |
| 修复后 balanced 重扫 | 2026-12-18 12:44:45 起（约 15.8 秒），**39%「证据不足，无法判定」**、low 一致性、6 个有效数值来源、7 个 ok（含中性元数据）、4 个失败（WasItAI `rate_limited`、Illuminarty `online_http_error`、isGenAI `upstream_scan_failed`、Hussein `gradio_error`）。报告 `reports/20260715165058-c2pa-fixed.*`（已用含验证器的新版重写） |

结论：**旧报告是误报**；外部专用 C2PA 读取器与本地原生 c2pa-python 一致确认此图无清单。旧 11:55:52 报告保留作误报证据。修复不仅移除全文件匹配，还只从真实元数据容器提取文本，并用原生验证器处理 JUMBF 载荷。

## 4. 离线夹具回归

命令：`python scripts/evaluate_fixtures.py`；结果 `reports/fixture-local-eval.json`（2026-12-18 12:21，10 张合计 5.41 秒）。来源与许可见 `tests/fixtures/provenance.json`。C2PA 验证器不影响这些无清单图的 ONNX 输出。

| 参考类别 | 夹具 | 综合指数 | 档位 | 一致性 | SMOGY | Community Forensics |
|---|---|---:|---|---|---:|---:|
| 生成 | flux2_max | 98% | 高度疑似 AI 生成 | medium | 100.0% | 99.16% |
| 生成 | flux2_pro | 95% | 高度疑似 AI 生成 | medium | 100.0% | 93.64% |
| 生成 | glm_image | 99% | 高度疑似 AI 生成 | medium | 100.0% | 99.89% |
| 生成 | gpt_image_1 | 96% | 高度疑似 AI 生成 | medium | 100.0% | 96.13% |
| 生成 | gpt_image_15 | 98% | 高度疑似 AI 生成 | medium | 100.0% | 98.69% |
| 实拍 | alps | 1% | 未发现明显 AI 生成证据 | medium | 0.00% | 0.74% |
| 实拍 | dog_blanket | 16% | 较可能非 AI 生成 | medium | 0.00% | 36.61% |
| 实拍 | misty_landscape | 17% | 较可能非 AI 生成 | medium | 0.00% | 41.01% |
| 实拍 | portrait | **41%** | **证据不足，无法判定** | **low** | **99.14%** | **8.11%** |
| 实拍 | waterfall | 18% | 较可能非 AI 生成 | medium | 0.00% | 43.06% |

首张冷态约 3.9 秒，同进程后续约 0.15–0.21 秒；方向正确率 10/10（50% 阈值）；冲突实拍人像降为低一致性。夹具仅 10 张，不能外推总体准确率。

## 5. live 在线扫描（三插槽配置，2026-12-18 12:18–12:19）

以下真实运行早于原生 C2PA 验证器接入；这三张图均无内嵌 C2PA 清单，验证器后续对同一文件返回 `manifest_present=false`，因此元数据仍中性、分数不变。报告已刷新为新引擎 ID 与示例显示标签。

### 5.1 生成样本 deep（12 个启用来源）

- 总耗时 **46.1 秒**（12:18:42–12:19:28）；本次 `light` 返回 42.6 秒（慢变量；之前快时 17.4 秒）。
- 阶段：3.97s 3/12 **95%** → 6.43s 4/12 95% → 6.85s 5/12 95% → 6.95s 6/12 95% → 7.31s 7/12 **92%** → 7.55s 8/12 **89%** → 8.68s 9/12 **91%** → 8.72s 10/12 **92%** → 17.86s 11/12 **91%** → 最终 **90%**。
- 最终：**90%「高度疑似 AI 生成」**，high 一致性，`partial=true`；9 个 ok（含中性元数据）、**8 个有效数值来源**、3 个失败。
- 视觉插槽（示例映射）：`screening`（DeepSeek Flash）0.86，4.03 秒；`light`（Sol）0.43，42.60 秒；`flagship`（Astra）0.69，14.34 秒。
- 其余：SMOGY 1.0（3.78s）、Community Forensics 0.9364（3.94s）、Illuminarty 0.895（7.28s）、RAIW 0.9695（5.16s）、SDXL Detector 0.9998（5.20s）；元数据中性。
- 失败：WasItAI `rate_limited`（402）、isGenAI `upstream_scan_failed`（HTTP 200 但 SCAN FAILED）、Hussein `gradio_error`。
- 融合：本地族 95.0%（44% 有效权重）、在线族 95.3%（22%）、视觉族 64.5%（33%）。

### 5.2 实拍 alps balanced（11 个启用来源，含 light、不含 flagship）

- 总耗时 **9.58 秒**（12:19:28–12:19:38）；阶段：0.43s 3/11 **1%** → 2.91s 4/11 1% → 3.16s 5/11 1% → 3.30s 6/11 1% → 3.39s 7/11 1% → 3.78s 8/11 **2%** → 3.78s 9/11 2% → 4.31s 10/11 **4%** → 最终 **4%**。
- 最终：**4%「未发现明显 AI 生成证据」**，high 一致性，`partial=true`；8 个 ok（其中元数据中性）、**7 个有效数值来源**、3 个失败（同上）。
- 结果：SMOGY 0.0%、Community Forensics 0.74%、Illuminarty 1.2%、RAIW 14.26%、SDXL Detector 0.058%、screening 8.0%、light 12.0%。
- 融合：本地族 1.4%、在线族 4.5%、视觉族 16.8%（归一权重 44/22/33%）。

## 6. 在线来源探针（v2 记录，仍然有效）

| 来源 | 探针样本 | 返回 | 结论 |
|---|---|---|---:|
| isGenAI → Sightengine | 生成 flux2_pro | AI 0.91（detected） | 曾成功；随后多次 HTTP 200 `SCAN FAILED`，现在按 error 降级 |
| isGenAI → Sightengine | 实拍 dog_blanket | AI 0.001（not_detected） | 数值可直接用；元数据/证据随响应变化 |
| HF Space · Hussein | 生成 flux2_pro | AI 0.0317（判 Real） | 明显漏检；后续多为 `gradio_error`；小权重 |
| HF Space · Hussein | 实拍 alps | AI 0.116 | 可用时自报 calibrated |
| HF Space · RAIW | 生成 flux2_pro | AI 0.9695，预测 `flux:flux_1_dev` | 近期 live 仍成功 |
| HF Space · RAIW | 实拍 alps | AI 0.1426，abstained | 小权重/弃权声明 |
| HF Space · SDXL Detector | 生成 flux2_pro | artificial 0.9998 | 近期 live 仍成功；与 SMOGY 同源，低权重 |
| HF Space · SDXL Detector | 实拍 alps | artificial 0.00058 | 低权重 |

`doctor` 在线健康检查当时通过，但真实推理时 isGenAI/WasItAI/Hussein 仍会限额或实例失败；阶段结果与失败降级因此必要。

## 7. 性能、体积与边界

- 本地模型权重 377.45 MiB；C2PA 采用官方原生库，新增 vendor 约 24 MiB，无 GPU/模型下载；C2PA 本地验证相比元数据基线仅增加约几十毫秒到 0.1 秒量级（C.jpg 仅元数据报告 0.1 秒，包含导入/验证/渲染；无清单的原图 metadata 引擎 4.8 秒含图像载入与规则）。
- 新增依赖：`c2pa-python 0.39.1`（MIT OR Apache-2.0，wheel 内附许可证）、`toml 0.10.2`（MIT）；其他依赖沿用本机 cryptography/certifi/requests。
- 本轮新增 `c2pa-python`/`toml`；91 项测试 **26.61 秒**；真实 deep 本轮 46.1 秒（受 `light` 外部响应影响），真实 balanced 9.6 秒，含原生 C2PA 验证器的原误报图重扫 15.8 秒（其中元数据引擎约 4.8 秒）。
- 清理开发缓存后的最终目录实测 **430,247,299 字节 ≈ 410.32 MiB**（含模型 377.45 MiB、vendor 23.94 MiB、夹具 6.09 MiB、全部报告/截图/文档），仍低于 1 GB。官方 c2pa-python wheel 8.74 MiB 解包后为 23.94 MiB（含 toml 与许可证）。

## 8. 未验证 / 不能保证

- **C2PA 信任边界**：原生验证器给出 Valid/Trusted/Invalid；当前没有自定义信任锚 UI 或企业 PKI 导入，按 SDK 默认信任设置判断。`Valid` 并非 `Trusted`；`Trusted` 还需要签名者证书链受信任。未验证远程清单/时间戳在线（已禁用远程清单抓取和 OCSP 依赖），无清单的文件不能证明“没有 C2PA”之外的任何事实，清单断言也不自动是事实。
- **C2PA 支持格式**由 c2pa-python/原生 SDK 决定；未知/不支持的容器不会声称已通过验证。当前内嵌 vendor 是 Windows x64 轮子；其他平台按 `pyproject.toml` 执行 `python -m pip install -e .`，由 pip 安装相应平台的 `c2pa-python==0.39.1` wheel。
- **C2PA 不是准确率校准器**：有验证通过的 AI 声明时元数据引擎给 p=0.97 的专家启发式证据；如果同一图有矛盾像素/其他模型结果，最终仍由分层融合综合。
- 在线服务可用性/模型分数波动大；最新 deep 三个视觉模型分数为 86/43/69，说明它们是意见而非真值。某些在线来源经常限额失败，工具保证部分结果与降级，不保证每家成功。
- 配置：后台网关必须兼容 OpenAI Chat Completions（`base_url` + `/chat/completions` + `model` + `Authorization: Bearer`）；不兼容供应商特有参数/Responses API。`/models` 需 OpenAI 风格列表，缺少只让 doctor 警告。
- 示例配置模型（DeepSeek/Sol/Astra）只是示例；发布给他人前应修改 `config.json`，确保服务商允许图像输入和调用方式。旧的 `apis` 配置已被明确拒绝，请使用 `config.example.json`。
- 其余边界同 v2：夹具样本小；无并发批量/长期稳定性；无跨平台 GUI 自动化；不绕过在线服务访问控制。

## 9. 复现命令

```powershell
python -m aidetector doctor --offline       # 查看三插槽、Key 来源、C2PA 依赖与配置回退
python run_tests.py
python scripts/evaluate_fixtures.py
python -m aidetector scan tests/fixtures/c2pa/C.jpg --mode offline
python -m aidetector scan tests/fixtures/c2pa/CA.jpg --mode offline
python -m aidetector scan tests/fixtures/generated/flux2_pro.jpg --mode deep
python -m aidetector scan tests/fixtures/real/20260715165058.png --mode balanced
```

提示：`--engines` 只接受新角色 ID `screening,light,flagship`；旧 `deepseek,sol,astra` 已移除。要测试自己的服务，可将 `config.example.json` 复制为 `config.json` 并只改对应插槽的 `base_url`/`model`/Key。

## 10. v1.0.1 打包迁移复验（2026-12-18）

- 依赖声明由 `requirements.txt` 迁至 `pyproject.toml`：原 7 项运行时依赖全部保留在 `project.dependencies`，新增 `dev` extra（`pytest>=8`；Python 3.10 另加 `tomli>=2`）和 `aidetector = aidetector.cli:main` 控制台入口，旧 `requirements.txt` 已删除。
- 版本统一为 **1.0.1**：`pyproject.toml` 声明发行版本，`aidetector.__version__` 通过 `importlib.metadata` 读取已安装元数据，未安装的源码运行回退到同值；`config.VERSION` 直接引用它，CLI `--version`、GUI 版本标记、HTTP User-Agent 与报告 `tool.version` 同步。`tests/test_cli.py` 新增断言校验 pyproject、`__version__`、`config.VERSION` 与 CLI 输出一致。
- 打包验证：Python 3.13.14 / setuptools 84.0.0 成功构建 `aidetector-1.0.1-py3-none-any.whl`（约 0.1 MiB，仅含 Python 包，无模型/vendor 资源；METADATA 含全部 7 项运行时 `Requires-Dist`、`dev` extra 的 `pytest`/`tomli` 条件依赖与版本 1.0.1）。在新建的 `--system-site-packages` venv 中执行 `pip install --no-build-isolation --no-deps -e .` 成功；从仓库外运行所装 `aidetector.exe --version` 与 `python -m aidetector --version` 均输出 `AIDetector 1.0.1`，`importlib.metadata.version("aidetector")` 返回 `1.0.1`。
- 从仓库外运行已安装的 `aidetector doctor --offline`：本地核心可用，8 个模型文件的 SHA-256 全部通过；已安装入口离线扫描 `tests/fixtures/generated/flux2_pro.jpg` 得 95%、`tool.version=1.0.1`、`partial=false`。复验同时发现并修复 `doctor` 在非项目工作目录显示模型大小时对相对路径调用 `stat()` 的问题（`verify_models` 结果附带绝对 `path`）。