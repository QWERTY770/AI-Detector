# AIDetector · 本地多源 AI 生成图像检测工作台

把“这张图是不是 AI 生成的”拆成四条独立的证据链：**来源元数据、两个本地 ONNX 模型、六家在线检测器、三个视觉大模型**。每个来源单独记账，再按证据族加权融合；某个网站限额、接口报错或模型超时，不会拖垮整次检测，报告会明确标出 `partial`。

> 这是辅助筛查工具，不是来源鉴定、版权认定或法律取证结论。综合百分比是**启发式证据加权指数**，不是经过独立验证的作者概率。请结合原始来源、上下文与人工判断。

![AIDetector 桌面界面：12 个引擎的深度检测结果](docs/screenshots/gui-result.png)

## 立即使用

当前版本 **1.0.1**，需要 Python 3.10+。项目用 `pyproject.toml` 统一声明依赖、版本和 `aidetector` 命令入口。请在项目根目录以可编辑模式安装，再校验/补全 ONNX 模型文件。无需 GPU，也不需要为了运行而导入 PyTorch/Transformers。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m aidetector install-models
```

> 请使用 `-e`（editable）安装：`models/`、`vendor/`、`config.example.json` 和密钥文件都在源码树中按项目根目录读取，普通 wheel 不会包含这些运行时资源。需要运行自动化测试时改装开发依赖：`.\.venv\Scripts\python.exe -m pip install -e ".[dev]"`（额外安装 `pytest`，Python 3.10 还会安装 `tomli`）。激活虚拟环境后可直接写 `python` / `aidetector`；安装好的 `aidetector` 命令行入口与 `python -m aidetector` 等价，下文沿用后者。

### 桌面 GUI（推荐）

```powershell
python -m aidetector gui
```

也可以双击 `AIDetector-GUI.cmd`。界面支持拖入图片 / 选择文件、三种检测方案、自定义引擎、后台并行检测、**先显示离线模型阶段结果再随联网来源返回而刷新**、逐项证据卡与 JSON+HTML 报告导出。快捷键：`Ctrl+O` 选择文件，`Ctrl+Enter` 开始检测。

### 命令行 CLI

```powershell
# 默认：均衡模式。离线结果先到，随后打印联网来源与阶段百分比
python -m aidetector scan "D:\path\to\photo.jpg"

# 深度：在均衡基础上再加入 flagship 旗舰精查插槽（示例配置为更强的 Astra）
python -m aidetector scan "D:\path\to\photo.jpg" --mode deep

# 完全离线：只用元数据 + 两个本地模型，不上传图片
python -m aidetector scan "D:\path\to\photo.jpg" --mode offline

# 自选来源（逗号分隔；完整 ID 见下表）
python -m aidetector scan "D:\path\to\photo.jpg" --engines metadata,smogy,community_forensics,isgenai

# 指定报告名、只看摘要或只打印 JSON
python -m aidetector scan ".\photo.jpg" --out ".\reports\case-01.json"
python -m aidetector scan ".\photo.jpg" --mode offline --quiet
python -m aidetector scan ".\photo.jpg" --mode offline --no-save --print-json

# 环境与连通性诊断（不会上传图片，也不会显示密钥）
python -m aidetector doctor

# 模型缺失/损坏时按固定修订重新下载并做 SHA-256 校验
python -m aidetector install-models
```

`AIDetector.cmd` 是轻量封装，例如 `.\AIDetector.cmd scan photo.jpg --mode offline`。

## 三种方案：轻量视觉进入均衡，旗舰精查只在深度出场

| 方案 | 调用来源 | 是否联网上传图片 | 本机实测时间 |
| --- | --- | --- | --- |
| `offline` / 离线 | 元数据、SMOGY、Community Forensics | 否 | 新进程通常约 3–8 秒（含模型首次载入）；常驻后单张约 0.1–0.5 秒 |
| `balanced` / 均衡（默认） | 离线三项 + **6 家在线检测器** + `screening` 初筛 + `light` 轻量视觉 | 是 | 最新一轮 11 个启用来源 9.6 秒；受外部模型波动，常见约 10–60 秒 |
| `deep` / 深度 | 均衡全部（仍含轻量 `light`）+ `flagship` 旗舰精查 | 是 | 最新一轮 12 个启用来源 46.1 秒（本次轻量模型自身较慢）；快时约 17–20 秒；比均衡多一次强模型 API 调用 |

- 三个视觉模型是**按角色配置的插槽**：`screening`（初筛）、`light`（相对轻量的视觉模型，均衡与深度都调用）、`flagship`（规模更大、能力更强的旗舰精查，仅 `deep` 或自定义勾选）。代码不再写死任何供应商子项或具体 GPT 型号。
- 当前示例配置把 `screening` 配到 DeepSeek 官方源，把 `light` / `flagship` 配到 SurplusToken 中转站；这只是**一组可工作的示例**，不是对供应商的绑定。每个插槽的 `base_url`、`model`、API Key 来源都可以单独改，详见下文“配置”。
- 所有来源并行提交；三个视觉角色的提示词与权重和角色一致（`forensics-v2`）。融合权重表见下文。
- `--mode balanced` 是 CLI 默认；也可在 GUI 左侧切换。`--engines` 可覆盖预设，例如只调用 `metadata,wasitai,isgenai`。当前来源总数为 **12**：均衡启用 11、深度启用 12、离线启用 3。

## 阶段性结果：离线先显示，其余到达后自动刷新

均衡 / 深度 / 任意含联网来源的自定义模式，在 **元数据 + 两个本地模型都已完成** 后先给出阶段结果；不必等慢的 LLM。

![GUI 阶段结果：3/12 已完成时先显示 95%](docs/screenshots/gui-streaming.png)

- 通常约 **4 秒内**出现首份阶段结果（最新实测生成样本 3.97 秒显示 **95%**，最终在 46.1 秒收敛为 **90%**；上一轮快时为 17.4 秒收敛到 91%）。
- 之后每有一个在线检测器或视觉模型返回，GUI 会重新计算并刷新：
  - **进度条**与“已完成 x / y”；
  - **大号百分比、判定语、证据一致性、分歧提示**；
  - 四个证据族条、各来源证据卡（尚未返回的显示“等待中”，不是“不可用”）与结果摘要。
- 中途阶段报告会写入 `provisional: true`、`progress.pending_engines` 和各引擎状态 `pending`；失败的来源仍是 `error`，未返回的不会提前当作失败。
- 滚动位置会保留，自动刷新不会反复把结果页拉回顶部。**导出按钮只在全部完成后启用**；中途结果不落盘为最终报告（GUI 的当前预览除外）。如果某个来源最终失败，会保留其余结果并标 `partial`。
- CLI 也会在阶段快照到达时打印 `↻ 阶段结果 x/y：…%`，最终再打印完整摘要。离线模式没有远端慢源，不产生阶段快照，直接显示完整结果。
- 可在 [架构文档](docs/ARCHITECTURE.md) 查看事件流与快照数据结构。

## 十二个来源，分别回答什么

### 离线 / 元数据（3）

| ID | 类别 / 证据族 | 实现与输出 | 实测状态（2026-12-18） |
| --- | --- | --- | --- |
| `metadata` | 元数据 / `provenance_metadata` | 读 EXIF、XMP、PNG 文本、注释；**本地 c2pa-python 验证**内嵌清单并读取生成器、动作链、数字源类型、作者、素材与验证状态，辅以容器结构检查（PNG `caBX`、JPEG APP11 JUMBF、WebP `C2PA` 块）；另识别生成参数、工作流、`trainedAlgorithmicMedia`、AI 工具名与相机字段 | 本机规则，始终可用；中性时不参与数值融合；不扫描压缩像素区。验证通过的 AI 声明作为来源证据，Invalid 清单仅警告 |
| `smogy` | 本地模型 / `forensic_models` | [onnx-community/SMOGY-Ai-images-detector-ONNX](https://huggingface.co/onnx-community/SMOGY-Ai-images-detector-ONNX)，Swin，ONNX CPU，224 px，softmax 的 `artificial` 概率；**CC BY-NC 4.0** | 权重已下载并通过 SHA-256，推理约 0.1–0.2 秒（载入约 3–5 秒） |
| `community_forensics` | 本地模型 / `forensic_models` | [Community Forensics 2026-08 低清检测器](https://huggingface.co/Thermostatic/community-forensics-low-quality-detector-2026-08)，ViT-S/16 384，ONNX FP16，作者 Platt 校准，阈值 0.65；MIT | 权重已下载并通过 SHA-256，推理约 0.1–0.2 秒；社区微调，非 OwensLab 官方发布 |

### 在线检测器（6 家，全部默认包含在均衡与深度中）

| ID | 来源 | 返回的信号与解释 | 实测与注意事项 |
| --- | --- | --- | --- |
| `wasitai` | [WasItAI](https://wasitai.com/) · `Horus-V` | 公开网页接口返回方向与有序置信档位，**不是数值概率**；融合时用档位映射的伪概率，报告保留原始字段 | 可用时约 1–6 秒；免费访客额度很低，本机多次实测出现 **HTTP 402 `guest_credits_exhausted`**，随后自动降级并保留其他来源 |
| `illuminarty` | [Illuminarty](https://illuminarty.ai/) | 免费网页上传接口返回 AI 概率数值；无解释字段 | 本机两轮实测可用（生成样本约 89.5%，实拍约 1.2%）；额度/接口可能变化 |
| `isgenai` | [isGenAI](https://isgenai.com/) 免密钥 API（`POST /v1/check`） | 官方 OpenAPI 记录的公开接口；请求 `privacy=private`、`public_receipt=false`。聚合结果中取 `probabilistic_detector` 类的数值分；本次上游为 **Sightengine** `sightengine_genai`。只返回来源/水印证据而无概率时，不伪造分数；HTTP 200 但 `headline="SCAN FAILED"` 时按错误排除 | 新增来源，实测 2.2–5.1 秒；生成样本 0.91，实拍狗图 0.001。文档允许共享容量不足时 429，本工具按 `Retry-After` 做至多一次、最多 4 秒的有限重试；之后一次 live 调用出现 `SCAN FAILED`，被识别为 error 并降级。`private` 只表示不公开结果记录，仍会发送给其服务端和适配器 |
| `hf_hussein` | [HF Space · Hussein Elsaadi AI Image Detector](https://huggingface.co/spaces/husseinelsaadi/ai-image-detector) | Gradio 在线实例；CLIP 系模型，作者称覆盖 1100+ 生成器并做温度校准（返回 `Probabilities` 与校准说明）；CC-BY-NC-4.0 | 新增来源，实测 0.0317（生成样本，**漏检**）、0.116（实拍）；之后在完整扫描中碰到 `gradio_error`（ZeroGPU 配额/实例临时问题），自动降级。权重较低，不能单独定案 |
| `hf_wiltodelta` | [HF Space · RAIW Source Classify](https://huggingface.co/spaces/wiltodelta/ai-image-detector) | Gradio CPU 实例，`raiw-source-classify`；返回 `synthetic_probability`、`synthetic_detected`、预测生成器家族（10 类归因） | 新增来源，实测生成样本 0.9695（预测 flux 家族）、实拍 0.1426（弃权、未达判定阈值）；约 0.6–4.6 秒。它检测像素管线，不是 SynthID/隐秘水印验证 |
| `hf_arkiit` | [HF Space · SDXL Detector (Arkiit)](https://huggingface.co/spaces/arkiitkgp/ai-image-detector) | Gradio CPU 实例，底层 [Organika/sdxl-detector](https://huggingface.co/Organika/sdxl-detector)；返回 artificial/human 概率 | 新增来源，实测生成样本 0.9998、实拍 0.00058；约 3–7 秒。模型较老、与 SMOGY 同源基座，去相关价值有限，故只给小权重 |

> 这四个新增在线来源（isGenAI 与三个社区 Hugging Face Space）都经过真实上传实测；社区实例可能休眠、重建、限额或改变输出。适配器只按公开 API / Gradio 正常上传流程调用，不绕过人机验证，不重试无限次。在线失败是预期状态，不是脚本崩溃。

### 视觉大模型（3 个角色插槽，均为可替换的 OpenAI 兼容接口）

| ID | 角色 / 预设 | 模型与提示词 | 实测与定位 |
| --- | --- | --- | --- |
| `screening` | 初筛 / 均衡 + 深度 | **示例配置**：DeepSeek 官方 `https://api.deepseek.com/v1` 的 `deepseek-flash`；提示词是快速保守初筛 | 最新生成样本 0.86（4.0 秒）；权重 0.80、T=1.4 |
| `light` | **轻量视觉模型** / 均衡 + 深度 | **示例配置**：`gpt-6.2-sol`（经 SurplusToken）；`forensics-v2` 的轻量快筛角色 | 最新生成样本 0.43（当次 42.6 秒，模型侧较慢）；权重 0.90、T=1.35 |
| `flagship` | **规模更大、能力更强的旗舰精查** / **仅深度（或自定义）** | **示例配置**：`gpt-6.3-astra`（经 SurplusToken）；`forensics-v2` 的旗舰深入排查角色 | 最新生成样本 0.69（14.3 秒）；权重 1.30、T=1.10 |

三个角色 ID（`screening` / `light` / `flagship`）是引擎与融合的稳定标识；界面显示的模型名称来自各插槽的 `label`（没填时回退为 `model` id）。模型的 `base_url`、`model`、`api_key`、`api_key_env`、`api_key_file`、超时和最大 token 数都在每个角色插槽内分别配置。示例中的产品名只存在于 [config.example.json](config.example.json)，不写死在 Python 代码里。

**为什么没有把 Hive / Optic 列为固定来源？** 调研时旧 Hive AI-generated-content demo 地址已不可用，Hive 主页将演示入口指向的新站点已变成其他服务；`optic.xyz` 也已不再提供原来的 Optic AI or Not 界面。它们不能稳定作为检测来源。本次只集成当时可实际调用的公开 API 和正在运行的在线实例；访问失败会明确显示并对其他来源降级。

## 综合评分：不是简单平均

四个证据族的默认预算为：

| 证据族 | 基础权重 | 组内来源（权重，温度 T） |
| --- | ---: | --- |
| 本地模型 | 40% | Community Forensics（1.30，1.0），SMOGY（0.90，1.8） |
| 在线检测器 | 20% | isGenAI（1.20，1.0）；WasItAI（1.00，1.0）；Illuminarty（0.95，1.4）；RAIW（0.95，1.10）；Hussein（0.70，1.15）；SDXL Detector（0.65，1.20） |
| 视觉大模型 | 30% | flagship（1.30，1.10），light（0.90，1.35），screening（0.80，1.4） |
| 来源元数据 | 10%，再乘证据倍数 | 生成参数/来源断言 ×1.0；AI 软件名 ×0.85；只有相机 EXIF ×0.5；中性 ×0 |

1. 各引擎概率先裁剪到 `[0.001, 0.999]` 并取 logit；未校准的 softmax 会再做温度缩放 `T` 与 ±6 限幅，避免一个 99.9999% 支配结果。
2. 族内按上表权重平均 logit；族间按可用族权重重新归一后融合。**6 家在线检测器都在同一个 20% 在线族内分摊权重**——多接来源不会把在线族总预算乘以 6；同样，在均衡中加入 `light`、深度再加入 `flagship` 只丰富视觉族内部的意见，而不是按模型个数直接加票。
3. 元数据缺失、未启用、失败或超时的来源都不参与评分（不是投 0 分）；缺失只降低“覆盖率”与一致性等级。阶段快照中尚未返回的来源同样不参与，但用 `pending` 标明。
4. `方向一致度` 是按有效来源权重统计的“站在最终方向一侧”的比例；`覆盖率` 是请求的证据族预算中实际收到可用信号的比例。它们反映证据是否相互支持，不是模型准确率。融合版本为 `hierarchical-logit-v2`。

### 结果分档

| 加权指数 | 界面与报告用语 |
| ---: | --- |
| ≥85% | 高度疑似 AI 生成 |
| 65%–<85% | 较可能为 AI 生成 |
| 35%–65% | 证据不足，无法判定 |
| ≤35% 且 >15% | 较可能非 AI 生成 |
| ≤15% | 未发现明显 AI 生成证据 |

**一致性等级**：`多源证据一致`（至少 3 个证据族、覆盖 ≥75%、方向一致度 ≥80%、指数在极端区）；`证据方向较一致`；`证据有限或存在分歧`；完全没有可用数值信号时为 `证据不足`，此时指数是 `null` 而不是 0%。阶段结果通常只拿到本地族，覆盖率还不够，所以会合理显示“证据有限或存在分歧”；它不是最终的低质量结论。完整公式、边界和权重在 [架构与判定方法](docs/ARCHITECTURE.md)。

这套权重是**专家启发式**，没有在大型独立基准上拟合“真实世界准确率”。报告保留每个原始分数、温度、logit、族内权重和族概率，方便审计，也欢迎按自己的标注集重新标定。

## 部分失败与隐私

- 在线服务限额、实例错误、不可达、超时或返回格式改变，只在对应引擎卡片显示“不可用”与可读原因；未返回的显示“等待中”，会随后自动更新；其余结果继续。最终若仍有失败，综合区显示“部分结果”，`partial=true`；全部失败且无本地信号时返回“证据不足”而不是假百分比。
- 下方实例展示了 WasItAI 额度耗尽 + 一个 HF Space 临时错误时的部分结果（还能看到 isGenAI 与后续在线来源）：

![部分结果：WasItAI/某个 HF Space 失败时仍显示其他来源](docs/screenshots/gui-partial-detail.png)

- **完全离线**：`--mode offline` 或 GUI 的“离线”方案只运行元数据与两个 ONNX 模型。在线方案在 CLI 开头列出全部会接收图片的来源；GUI 左侧有固定隐私说明。
- **在线检测器**会收到原图（JPEG/PNG/WebP 且 ≤8 MB 时）或归一化 JPEG（其他格式/更大图片）；**视觉 API** 收到最长边 896 px、JPEG 质量 85 的有损缩略图和固定提示词。不会发送本地文件名、路径或 API Key 给在线检测器。isGenAI 请求显式设为 `privacy=private`、`public_receipt=false`；其文档说明 `private` 是**不公开结果记录，不代表只在本地处理**。3 个 HF Space 由社区运行，上传副本进入其临时存储；敏感图片请使用离线模式或自定义仅可信来源。
- **API Key 按插槽分别配置**：`vision_models.<slot>` 下可填 `api_key_env`（环境变量名，示例为 `AIDETECTOR_SCREENING_API_KEY` / `AIDETECTOR_LIGHT_API_KEY` / `AIDETECTOR_FLAGSHIP_API_KEY`）、字面量 `api_key` 或 `api_key_file`（示例用 `key-deepseek.txt` 与 `key.txt`）。优先级：非空环境变量 → `api_key` → `api_key_file`。Key 只用于对应插槽的 `Authorization` 头；写报告和终端前会脱敏，错误详情中出现的 Key 也会替换为 `[REDACTED]`。**`config.json` 已加入 `.gitignore`**，适合保存字面量 Key，切勿提交它；更推荐环境变量或单独被忽略的 key 文件。示例文件不含真实密钥。
- **代理**：默认 `auto`，顺序为 `HTTPS_PROXY`/`HTTP_PROXY`/`ALL_PROXY` 环境变量 → Windows 当前用户系统代理 → 直连。可加 `--proxy direct` 强制直连，或 `--proxy http://host:port` 指定。`doctor` 会显示解析后的代理主机（不显示账号密码）。
- **元数据 / C2PA**：不把 GPS 坐标写入报告；C2PA 使用官方 `c2pa-python` 在本机读取并验证内嵌清单（不抓取远程清单、不联网验证）；不把元数据缺失当成真实证据。
- 原始图片只读取、不改写。报告会包含文件名、完整 SHA-256、内嵌缩略图以及经核验的 C2PA 声明与动作链；分享报告前请自行考虑敏感信息。默认均衡会把图片发送给 **6 家在线检测器 + 所选视觉插槽的 API**，对隐私敏感的场景请选择 offline 或自定义。

## C2PA 内容凭证：原生读取、验证与误报修复

### 已集成官方 C2PA 验证器

工具现在内嵌 CAI 官方 [c2pa-python 0.39.1](https://github.com/contentauth/c2pa-python)（原生 SDK 0.92.4，约 24 MiB 解包体积；Windows x64 轮子与 `toml` 放在 `vendor/`，同时在 `pyproject.toml` 的 `project.dependencies` 中声明 `c2pa-python==0.39.1` 与 `toml>=0.10.2`）。元数据引擎会在本机：

- 读取并验证内嵌 Content Credentials manifest store，强制关闭 `verify.remote_manifest_fetch`，不会为验证访问网络；
- 读取活动清单的 `claim_generator`、签名信息、作者、素材/父级 ingredients、动作链（`c2pa.created`、`c2pa.edited`、`c2pa.color_adjustments` 等）、`digitalSourceType` 和验证状态/代码；
- 区分 `validation_state`：**`Valid`** = 声明签名与内容哈希有效，但签名者未被当前信任锚认可（`signer_trusted:false`）；**`Trusted`** = 还需要签名者证书链通过信任锚；**`Invalid`** = 内容/签名不匹配，可能被篡改。`Valid` 绝不冒充 `Trusted`；
- 只有密码学有效（`Valid`/`Trusted`）的清单中的 AI/算法生成声明才作为来源证据。`algorithmicMedia`、`trainedAlgorithmicMedia`、`compositeWithTrainedAlgorithmicMedia` 会触发 `c2pa_ai_provenance`；**无效/篡改清单只给 `c2pa_validation_failed` 警告，不抬高 AI 概率**；
- 在 HTML 报告、CLI 输出和 GUI 元数据卡片里展示可读凭证：验证状态、签名者信任、生成器、动作链（中文标签）、数字源类型、作者声明、素材链、失败码及可展开的完整摘要；
- 没有清单时保持中性；有效但未声明 AI 的清单（如仅编辑/调色）只记录 `c2pa_valid_manifest`，不产生 AI 概率。

**真实样本验证：** 使用 digital-watermarking C2PA 页面指向的两张 [c2pa-rs 官方夹具](https://github.com/contentauth/c2pa-rs/tree/main/sdk/tests/fixtures)：

- [C.jpg](tests/fixtures/c2pa/C.jpg)（生成示例）：`validation_state=Valid`、签名者 `untrusted`、`c2pa.created`、`digitalSourceType=algorithmicMedia`、作者 John Doe、生成器 `make_test_images/0.33.1 c2pa-rs/0.33.1` → 触发 `c2pa_ai_provenance`。可读报告：[c2pa-sample-ai.html](reports/c2pa-sample-ai.html) / [JSON](reports/c2pa-sample-ai.json)。
- [CA.jpg](tests/fixtures/c2pa/CA.jpg)（编辑示例）：`Valid`、`untrusted`，动作链 `c2pa.opened` → `c2pa.color_adjustments`，素材 `A.jpg`（`parentOf`），**未声明 AI 生成** → 不产生 AI 数值证据。可读报告：[c2pa-sample-edited.html](reports/c2pa-sample-edited.html) / [JSON](reports/c2pa-sample-edited.json)。
- 将 C.jpg 的压缩数据改 1 字节后，`validation_state=Invalid`、`failure_codes` 含 `assertion.dataHash.mismatch`，`verified_ai_declaration=false`，元数据证据降为中性；测试覆盖此篡改路径。
- 样本来自 [unStone/digital-watermarking 的 C2PA 模块](https://github.com/unStone/digital-watermarking/blob/main/assets/c2pa.js)（纯前端读取展示、不做证书链验签）与官方 c2pa-rs 夹具；本项目改用 CAI 原生验证库，因此能额外给出签名/哈希验证、验证代码与签名者信任状态。样本仅用于读取/验证回归，不代表真实世界准确率或凭证签发者身份背书。

## 实际验证结果（摘要）

- **91 项自动化测试全部通过**（`python run_tests.py`；最终运行 26.61 秒）。覆盖元数据规则、C2PA 结构性正/负例与本次误报回归、原生 C2PA 验证器读取真实 Content Credentials、AI 声明/仅编辑清单区分、篡改清单降级、HTML/CLI 凭证展示、无效/截断图片、两个本地模型真实推理、在线解析器、isGenAI `SCAN FAILED`、三插槽独立 URL/模型/Key、阶段快照融合、模拟慢模型时 GUI 先显示 95% → 最终刷新为其他百分比、密钥脱敏、CLI 与导出。
- **离线夹具回归**：5 张来源标注的现代生成图 + 5 张实拍照片；5/5 生成图被判“高度疑似 AI 生成”（95%–99%），4/5 实拍低于 50%，另 1 张真实人像被 SMOGY 强烈误报、Community Forensics 判真实 → 综合 **41%「证据不足，无法判定」**并降为低一致性。夹具仅 10 张，不能外推总体准确率。
- **全链路 deep（12 个启用来源）**：最新一轮生成样本总耗时 **46.1 秒**（本次 `light` 模型响应 42.6 秒，较慢；同类请求此前一轮为 17.4 秒）；3.97 秒先出现 95% 阶段结果，随后更新为 92/89/91/92/91% 等中间值，最终 **90%「高度疑似 AI 生成」**、high 一致性。三个视觉插槽本次返回 86% / 43% / 69%。WasItAI 402、isGenAI `SCAN FAILED`、Hussein 实例错误自动降级；Illuminarty、RAIW、SDXL Detector 与三个视觉模型仍完成，**8 个有效数值来源**。报告：[demo-generated-deep.json](reports/demo-generated-deep.json) / [HTML](reports/demo-generated-deep.html)，阶段轨迹：[timeline](reports/demo-generated-deep-timeline.json)，首个阶段快照：[provisional](reports/demo-provisional.json)。
- **真实照片 balanced（11 个来源，含 light、不含 flagship）**：Wikimedia Commons 的 Fronalpstock 实拍照，最新一轮 **9.6 秒**；0.43 秒先显示 1%，随后更新至 2%、4%；最终 **4%「未发现明显 AI 生成证据」**、high 一致性；WasItAI / isGenAI / Hussein 失败，Illuminarty、RAIW、SDXL、初筛与轻量视觉等 **7 个有效数值来源**完成，标明部分结果。报告见 [reports/demo-real-balanced.json](reports/demo-real-balanced.json) / [HTML](reports/demo-real-balanced.html)。
- **误报截图复扫**：旧报告对应的原图用新版 balanced 重新扫描（含原生验证器），结果 **39%「证据不足，无法判定」**、6 个有效数值来源；`manifest_present=false`、`validation_state=null`，元数据确认无 C2PA/JUMBF 标记。见上文 C2PA 小节及 [修复后报告](reports/20260715165058-c2pa-fixed.html)。
- **资源实测**：全新离线进程峰值常驻内存约 590 MiB（含 ORT/NumPy/Pillow），无需 GPU。项目总硬盘空间占用约 0.4 GB。
- **v1.0.1 打包复验**：成功构建 `aidetector-1.0.1` wheel，并在隔离 venv 中实际验证 `pip install -e .`、`aidetector --version`、`aidetector doctor --offline` 与已安装入口的离线扫描（95%，`tool.version=1.0.1`）。

更详细的时间线、逐夹具表、测试项与限制见 [验证记录](docs/VALIDATION.md)。

## 配置

配置使用三个**按角色命名、与供应商无关**的独立插槽；每个插槽有自己的地址、模型 ID 和 Key：

```json
{
  "network": { "proxy": "auto" },
  "vision_models": {
    "screening": {
      "label": "初筛 · DeepSeek Flash",
      "base_url": "https://api.deepseek.com/v1",
      "model": "deepseek-flash",
      "api_key": "",
      "api_key_env": "AIDETECTOR_SCREENING_API_KEY",
      "api_key_file": "key-deepseek.txt",
      "timeout_s": 150,
      "max_tokens": 3000
    },
    "light": {
      "label": "轻量视觉 · Sol",
      "base_url": "https://surplustoken.com/v1",
      "model": "gpt-6.2-sol",
      "api_key": "",
      "api_key_env": "AIDETECTOR_LIGHT_API_KEY",
      "api_key_file": "key.txt",
      "timeout_s": 200,
      "max_tokens": 900
    },
    "flagship": {
      "label": "旗舰精查 · Astra",
      "base_url": "https://surplustoken.com/v1",
      "model": "gpt-6.3-astra",
      "api_key": "",
      "api_key_env": "AIDETECTOR_FLAGSHIP_API_KEY",
      "api_key_file": "key.txt",
      "timeout_s": 200,
      "max_tokens": 900
    }
  },
  "online": {
    "isgenai_timeout_s": 70,
    "isgenai_max_retries": 1,
    "hf_space_timeout_s": 100
  },
  "models": { "smogy": { "onnx_threads": 4 } },
  "vlm": { "max_side": 896, "jpeg_quality": 85 }
}
```

上例即 [config.example.json](config.example.json)：`screening` 使用 DeepSeek 官方源，`light`/`flagship` 使用你的 SurplusToken 中转站，展示两种来源可混用。你可以把任一插槽的 `base_url` / `model` 改为任何支持图像输入的 OpenAI 兼容 `chat/completions` 服务，不必叫 DeepSeek / SurplusToken，也不必用 GPT-6.x 模型。

- **加载顺序**：显式 `--config` / `AIDETECTOR_CONFIG` → 项目根目录 `config.json` → 无 `config.json` 时回退到 `config.example.json`（本机因此可开箱使用）。复制示例为 `config.json` 后即可任意修改；`config.json` 已被 `.gitignore` 忽略。显式指定的配置文件不存在会直接报 `config_not_found`。
- **Key 来源（每插槽独立）**：非空 `api_key_env` 指定的环境变量 → 非空字面量 `api_key` → `api_key_file` 文件内容。`api_key` 直接写在 `config.json` 中不会出现在报告或日志里，但请勿提交 `config.json`；示例默认留空。`api_key_file` 相对路径先找配置文件同目录，再找项目根目录。
- **显示名称**：`label` 只影响界面/报告里的人类可读名称；留空回退为 `model` id。真正的调用模型与地址分别来自该插槽的 `model` 和 `base_url`；结果 JSON 的 `details.role` / `details.model_requested` / `details.base_url` 可用于审计。
- 在线来源单独开关：GUI 的“自定义引擎”勾选，或 CLI `--engines` 显式列举；例如不想要社区 Space，可用 `--engines metadata,smogy,community_forensics,wasitai,illuminarty,isgenai,screening,light`。

`python -m aidetector doctor` 会检查：Python/依赖、CPU/内存、两个模型文件和 SHA-256、每个视觉插槽的 `base_url`/`model`/Key 来源（Key 不回显）、解析出的代理、Hugging Face/各在线来源/各视觉 API 的可达性及所配置模型是否在列表里。`doctor` 只做 GET / 健康检查，不上传图片；它只能确认站点/接口当下在线，不代表实际检测一定成功。

如果迁移到另一台机器，请保留 `models/`，在项目根目录执行 `python -m pip install -e .`（依赖来自 `pyproject.toml`）。若丢失模型，运行 `python -m aidetector install-models`；下载地址固定在 manifest 的 Hugging Face revision 上，并逐个核对 SHA-256。

## 目录

```text
AIDetector/
├─ AIDetector.cmd / AIDetector-GUI.cmd  Windows 启动器
├─ pyproject.toml                项目元数据、依赖与命令行入口（版本 1.0.1）
├─ aidetector/                   CLI、GUI、取证、融合、在线/API 引擎
├─ models/
│  ├─ MANIFEST.json             固定修订、URL、SHA-256、许可证
│  ├─ smogy/                    SMOGY ONNX + 配置 + 作者卡
│  └─ community_forensics/      Community Forensics ONNX + 配置 + 作者卡
├─ tests/                       91 项自动化测试 + 13 张回归夹具（含两张 C2PA 样本与用户提供的误报原图）
├─ vendor/                      官方 c2pa-python 0.39.1 + toml（本地离线验证，约 24 MiB）
├─ scripts/evaluate_fixtures.py 离线夹具回归（非准确率基准）
├─ reports/                     最新 live 报告、阶段轨迹/快照、夹具回归
├─ docs/                       架构/方法、验证记录、界面截图
├─ config.example.json          无密钥配置示例
├─ run_tests.py                 离线测试入口
└─ README.md / THIRD_PARTY_NOTICES.md / LICENSE
```

关键实现：`aidetector/orchestrator.py`（并行、阶段快照与部分结果）、`aidetector/aggregation.py`（v2 分层融合）、`aidetector/metadata.py`、`aidetector/engines/online.py`（6 个在线适配器）、`aidetector/engines/llm.py`（`forensics-v2`）、`aidetector/gui.py`（后台线程与增量渲染）、`aidetector/reporting.py`（JSON/自包含 HTML）。

## 局限与负责任使用

- **检测不是证明**：经过社交平台压缩、裁切、二次编码、截图、滤镜、超分或对抗扰动的图片，准确率会下降。局部 AI 重绘/扩图可能被读成“真实”或“无法判定”；本次结果不判断是否“完全由 AI 生成”。
- **模型有盲区，而且新增来源并不都可靠**：SMOGY 对某些真实人像出现过 99% 强误报；Hussein Space 把本次 FLUX.2-pro 生成图判成 3.2% AI（明显漏检）并随后出现实例错误；RAIW 在实拍上只给 14.3% 的弱 AI 倾向但弃权；较老的 SDXL Detector 与 SMOGY 同源、可能有相关性。这些来源按较低权重计入同一在线族，不能单独定案。
- **元数据可被伪造/剥离**：AI 生成器可写相机字段，真实照片可被 AI 软件编辑并保留/不保留相机 EXIF；本工具仅报告并降权处理，不对 EXIF 做签名鉴定。C2PA 由官方 c2pa-python 做本地清单读取与签名/哈希验证，但 `Valid` 只表示内容与签名一致，**不等于签名者身份受信任或声明必然真实**；`Trusted` 需签名者通过信任锚。无清单、压缩像素中偶发字节均不会被当成凭证。
- **在线服务不稳定**：六家在线来源依赖第三方公开接口或社区实例，可能更改模型/响应、休眠、重启、加人机验证或耗尽额度；本工具不绕过验证。上线生产前应把关键来源替换为有 SLA 的付费 API，并重新校准权重。视觉 API 按各服务条款计费。
- **不要上传敏感图片**：在线模式会把图片发送给 6 家在线检测器及所选视觉 API；涉密、个人隐私或未授权素材请使用 `offline`。
- **合规**：结果不能单独用于指控、内容下架、司法或新闻真实性结论；请保留原始来源，给作者/被指控方回应的机会。代码 MIT；SMOGY 权重 CC BY-NC 4.0、Hussein 模型 CC BY-NC 4.0、RAIW/SDXL 等也各有许可，商业场景请核对或替换，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 主要资料与参考

- [SMOGY ONNX 模型卡](https://huggingface.co/onnx-community/SMOGY-Ai-images-detector-ONNX)（基座：<https://huggingface.co/Smogy/SMOGY-Ai-images-detector）>
- [Community Forensics low-quality detector (2026-08)](https://huggingface.co/Thermostatic/community-forensics-low-quality-detector-2026-08)
- [WasItAI](https://wasitai.com/) · [Illuminarty](https://illuminarty.ai/) · [isGenAI](https://isgenai.com/)（[OpenAPI](https://isgenai.com/openapi.json)）
- HF Spaces：[Hussein AI Image Detector](https://huggingface.co/spaces/husseinelsaadi/ai-image-detector) · [RAIW Source Classify](https://huggingface.co/spaces/wiltodelta/ai-image-detector) · [SDXL Detector (Arkiit)](https://huggingface.co/spaces/arkiitkgp/ai-image-detector)
- [IPTC Digital Source Type](https://cv.iptc.org/newscodes/digitalsourcetype/) · [C2PA](https://c2pa.org/) · [c2pa-python](https://github.com/contentauth/c2pa-python) · [unStone/digital-watermarking](https://github.com/unStone/digital-watermarking)
- [Thermostatic/frontier-synthetic-images-2026 数据集](https://huggingface.co/datasets/Thermostatic/frontier-synthetic-images-2026)（生成图夹具来源）
- 夹具的逐图来源和许可见 [tests/fixtures/provenance.json](tests/fixtures/provenance.json)
