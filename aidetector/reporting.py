"""Self-contained HTML reports and clear terminal summaries."""
from __future__ import annotations

import base64
import html
import json
import sys
from pathlib import Path
from typing import Any

from .aggregation import verdict_band
from .c2pa_validator import action_label, c2pa_display_lines
from .config import CATEGORY_LABELS, GROUP_BASE_WEIGHTS, GROUP_LABELS, GROUP_ORDER, PRESET_LABELS, VERSION
from .imaging import load_image_info, to_jpeg

STATUS_LABELS = {"ok": "已完成", "error": "不可用", "skipped": "未启用", "pending": "进行中"}
CATEGORY_TONE = {"local_model": "local", "online_detector": "online", "vision_model": "vision", "provenance": "meta"}


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _pct(probability: Any) -> str:
    try:
        return f"{float(probability) * 100:.0f}%"
    except (TypeError, ValueError):
        return "—"


def _engine_display(engine: dict) -> tuple[str, str]:
    if engine.get("status") == "pending":
        return "等待中", "na"
    if engine.get("status") != "ok":
        return STATUS_LABELS.get(engine.get("status", ""), "未知"), "na"
    if engine.get("ai_probability") is None:
        return "中性 / 无线索", "na"
    probability = float(engine["ai_probability"])
    return f"{probability * 100:.1f}%", ("ai" if probability >= 0.65 else "human" if probability <= 0.35 else "neutral")


def _embedded_preview(image_path: str | None) -> str:
    if not image_path:
        return ""
    try:
        info = load_image_info(image_path)
        encoded = to_jpeg(info, max_side=760, quality=82)
        return "data:image/jpeg;base64," + base64.b64encode(encoded).decode("ascii")
    except Exception:
        return ""


def _findings_html(engine: dict) -> str:
    details = engine.get("details") if isinstance(engine.get("details"), dict) else {}
    findings = details.get("findings")
    if not isinstance(findings, list) or not findings:
        return ""
    return "<ul class='findings'>" + "".join(f"<li>{_esc(item)}</li>" for item in findings) + "</ul>"


def _engine_card(engine: dict) -> str:
    display, tone = _engine_display(engine)
    latency_seconds = f"{float(engine.get('latency_ms', 0) or 0) / 1000:.2f}"
    details = engine.get("details") if isinstance(engine.get("details"), dict) else {}
    status = engine.get("status", "")
    status_class = {"ok": "ok", "error": "error", "skipped": "skipped", "pending": "pending"}.get(status, "skipped")
    category = engine.get("category", "")
    bits = [
        f"<div class='engine {status_class}' data-engine='{_esc(engine.get('id', ''))}'>",
        "<div class='engine-head'><div>",
        f"<span class='eyebrow'>{_esc(CATEGORY_LABELS.get(category, category))} · {_esc(engine.get('id', ''))}</span>",
        f"<h3>{_esc(engine.get('name', ''))}</h3></div><div class='engine-score {tone}'>{_esc(display)}</div></div>",
    ]
    if status == "ok":
        bits.append(f"<p class='engine-summary'>{_esc(engine.get('summary', ''))}</p>")
        findings = _findings_html(engine)
        if findings:
            bits.append(findings)
        alt = details.get("alternative_explanation")
        if alt:
            bits.append(f"<p class='alternative'><b>替代解释：</b>{_esc(alt)}</p>")
        fusion = engine.get("fusion") or {}
        fusion_text = ""
        if fusion.get("available"):
            fusion_text = (
                f"融合 logit {fusion.get('logit_used', 0):.2f} · 温控 T={fusion.get('temperature', 1)}"
                + (f" · 源内权重 {fusion.get('weight', 0):.2f}" if engine.get("id") != "metadata" else "")
            )
        elif fusion.get("limiting") == "neutral_metadata":
            fusion_text = "中性元数据：不参与融合"
        bits.append(
            "<div class='engine-foot'>"
            f"<span>{_esc(latency_seconds)} 秒</span>"
            f"<span>{_esc(fusion_text)}</span>"
            "</div>"
        )
        if details:
            bits.append(
                "<details class='raw'><summary>技术细节</summary><pre>"
                + _esc(json.dumps(details, ensure_ascii=False, indent=2))
                + "</pre></details>"
            )
    elif status == "pending":
        bits.append("<p class='engine-summary'>该来源尚未返回；到达后会自动重算综合结果。</p>")
        bits.append("<div class='engine-foot'><span>等待中</span><span>尚未计入综合评分</span></div>")
    elif status == "error":
        error = engine.get("error") or {}
        bits.append(f"<p class='engine-summary'><b>{_esc(error.get('code', 'unavailable'))}</b> — {_esc(error.get('message', '该来源不可用。'))}</p>")
        if error.get("detail"):
            bits.append(f"<p class='error-detail'>{_esc(error.get('detail'))}</p>")
        bits.append(f"<div class='engine-foot'><span>耗时 {_esc(latency_seconds)} 秒</span><span>已从融合中排除</span></div>")
    else:
        bits.append("<p class='engine-summary'>当前模式未启用该来源。</p>")
    bits.append("</div>")
    return "".join(bits)


def _render_c2pa_section(metadata: dict) -> str:
    """Readable Content Credentials card for the native c2pa-python result."""
    c2pa = ((metadata or {}).get("fields") or {}).get("c2pa") or {}
    if not isinstance(c2pa, dict) or not c2pa.get("manifest_present"):
        return ""
    validator = c2pa.get("validator") if isinstance(c2pa.get("validator"), dict) else {}
    active = c2pa.get("active_manifest") if isinstance(c2pa.get("active_manifest"), dict) else {}
    state = str(c2pa.get("validation_state") or "未知")
    valid = c2pa.get("cryptographically_valid")
    trusted = c2pa.get("signer_trusted")
    signer_trust = str(c2pa.get("signer_trust") or "unknown")
    validity_chip = "ok" if valid else "bad" if valid is False else "warn"
    trust_chip = "ok" if trusted else "bad" if signer_trust == "untrusted" else "warn"
    validity_text = "通过" if valid else "失败" if valid is False else "未知"
    trust_text = "受信任（Trusted）" if trusted else "未受信任（untrusted）" if signer_trust == "untrusted" else "未知"
    chips = (
        f"<span class='c2pa-chip {validity_chip}'>密码学/哈希验证：{_esc(validity_text)}</span>"
        f"<span class='c2pa-chip {trust_chip}'>签名者信任：{_esc(trust_text)}</span>"
        f"<span class='c2pa-chip'>validation_state：{_esc(state)}</span>"
        f"<span class='c2pa-chip'>{len(c2pa.get('manifests') or [])} 份清单</span>"
    )
    actions = active.get("actions") if isinstance(active.get("actions"), list) else []
    action_rows = ""
    for item in actions[:30]:
        if not isinstance(item, dict):
            continue
        src = str(item.get("digital_source_type") or "")
        src_short = src.rstrip("/").rsplit("/", 1)[-1] if src else "—"
        action_rows += (
            "<tr>"
            f"<td><b>{_esc(action_label(item.get('action')))}</b><br><span class='c2pa-code'>{_esc(item.get('action') or '')}</span></td>"
            f"<td>{_esc(item.get('software_agent') or '—')}</td>"
            f"<td>{_esc(src_short)}</td>"
            "</tr>"
        )
    actions_html = (
        "<div class='c2pa-sub'><div class='eyebrow'>Action chain · 声明动作</div>"
        "<table class='c2pa-table'><thead><tr><th>动作</th><th>软件代理</th><th>数字源类型</th></tr></thead>"
        f"<tbody>{action_rows}</tbody></table></div>"
        if action_rows else ""
    )
    types = active.get("digital_source_types") if isinstance(active.get("digital_source_types"), list) else []
    types_html = "".join(f"<code class='c2pa-type'>{_esc(str(item).rstrip('/').rsplit('/', 1)[-1])}</code>" for item in types[:12]) or "<span class='c2pa-muted'>未声明</span>"
    authors = active.get("authors") if isinstance(active.get("authors"), list) else []
    ingredients = active.get("ingredients") if isinstance(active.get("ingredients"), list) else []
    ingredients_html = "；".join(
        f"{_esc(item.get('title') or '未命名素材')} <span class='c2pa-muted'>({_esc(item.get('relationship') or '—')}，{_esc(item.get('format') or '')})</span>"
        for item in ingredients[:10] if isinstance(item, dict)
    ) or "<span class='c2pa-muted'>无</span>"
    status_items = c2pa.get("validation_status") if isinstance(c2pa.get("validation_status"), list) else []
    failures_html = "".join(
        f"<li><code>{_esc(item.get('code') or '')}</code> {_esc(item.get('explanation') or '')}</li>"
        for item in status_items[:10] if isinstance(item, dict)
    )
    failure_block = f"<div class='c2pa-failures'><b>验证器记录</b><ul>{failures_html}</ul></div>" if failures_html else ""
    details_payload = {
        "validator": validator,
        "validation_state": state,
        "cryptographically_valid": valid,
        "signer_trusted": trusted,
        "signer_trust": signer_trust,
        "failure_codes": c2pa.get("failure_codes") or [],
        "success_codes": c2pa.get("success_codes") or [],
        "validation_status": status_items,
        "manifests": c2pa.get("manifests") or [],
    }
    generator = active.get("claim_generator") or "—"
    title = active.get("title") or "未命名清单"
    format_name = active.get("format") or "—"
    return f"""
  <section class="section">
    <div class="section-head"><div><div class="kicker">Content Credentials · 本地验证</div><h2>C2PA 内容凭证</h2></div><div class="section-note">c2pa-python {_esc(validator.get('version') or '—')} · SDK {_esc(validator.get('sdk_version') or '—')} · 远程清单抓取关闭</div></div>
    <div class="card c2pa-card">
      <div class="c2pa-chips">{chips}</div>
      <div class="c2pa-top">
        <div><div class="eyebrow">Active manifest</div><h3>{_esc(title)}</h3><p class="c2pa-generator">生成器声明：<b>{_esc(generator)}</b> · 格式 {_esc(format_name)}</p></div>
        <div><div class="eyebrow">Declared digital source types</div><div class="c2pa-types">{types_html}</div><p class="c2pa-muted">作者声明：{_esc('、'.join(str(x) for x in authors[:6]) or '—')}</p></div>
      </div>
      {actions_html}
      <div class="c2pa-sub"><div class="eyebrow">Ingredients · 素材来源</div><p class="c2pa-ingredients">{ingredients_html}</p></div>
      {failure_block}
      <details class="raw"><summary>查看验证代码与清单摘要</summary><pre>{_esc(json.dumps(details_payload, ensure_ascii=False, indent=2))}</pre></details>
    </div>
  </section>
"""


def render_html_report(report: dict, image_path: str | None = None) -> str:
    """Render the entire report with no external resources or scripts."""
    assessment = report.get("assessment", {})
    tone = assessment.get("tone", "neutral")
    p = assessment.get("ai_probability")
    percent = assessment.get("percent")
    percent_display = percent if percent is not None else 0
    tone_colors = {"ai": "#dc5b35", "warn": "#d8842e", "neutral": "#9b8a60", "human": "#1e7b67"}
    accent = tone_colors.get(tone, tone_colors["neutral"])
    tool = report.get("tool", {})
    image = report.get("image", {})
    mode_label = tool.get("mode_label", PRESET_LABELS.get(tool.get("mode", ""), "自定义"))
    engines = report.get("engines", [])
    groups = report.get("aggregation", {}).get("groups", {})
    metadata = report.get("metadata", {}) or {}
    preview = _embedded_preview(image_path)
    preview_html = (
        f"<img class='preview' src='{preview}' alt='待检测图片缩略图'>" if preview else "<div class='preview-empty'>无预览</div>"
    )
    group_cards = []
    for gid in GROUP_ORDER:
        group = groups.get(gid, {})
        available = bool(group.get("available"))
        gp = group.get("probability")
        width = max(2, int((gp or 0) * 100)) if available else 0
        group_cards.append(
            "<div class='group-card" + ("" if available else " off") + "'>"
            f"<div class='group-head'><span>{_esc(GROUP_LABELS.get(gid, gid))}</span><b>{_pct(gp) if available else '—'}</b></div>"
            f"<div class='bar'><i style='width:{width}%;background:{accent if available else '#c7c1b4'}'></i></div>"
            f"<div class='group-note'>基础权重 {int(GROUP_BASE_WEIGHTS.get(gid, 0) * 100)}%"
            + (f" · 占有效权重 {int((group.get('normalized_weight') or 0) * 100)}%" if available else " · 未提供可用信号")
            + "</div></div>"
        )
    signal_html = ""
    for sig in metadata.get("signals", []):
        signal_html += (
            "<li>"
            f"<span class='signal-code'>{_esc(sig.get('code', ''))}</span>"
            f"<div><b>{_esc(sig.get('label', ''))}</b><small>{_esc(sig.get('evidence', ''))}</small></div>"
            "</li>"
        )
    if not signal_html:
        signal_html = "<li class='empty-signal'><div><b>未发现可用的来源标记</b><small>很多平台会清除元数据；缺少标记不代表图片不是 AI 生成。</small></div></li>"
    cards = "".join(_engine_card(engine) for engine in engines)
    c2pa_section = _render_c2pa_section(metadata)
    confidence = assessment.get("confidence_label", "")
    agreement = assessment.get("agreement")
    coverage = assessment.get("coverage")
    failed = assessment.get("failed_engines", 0)
    raw_json = json.dumps(report, ensure_ascii=False, indent=2)
    evidence_meta = metadata.get("evidence", {})
    image_line = f"{_esc(image.get('width', '?'))} × {_esc(image.get('height', '?'))} · {_esc(image.get('format', ''))} · {image.get('size_bytes', 0) / 1048576:.2f} MB"
    html_doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AIDetector 报告 · {_esc(assessment.get('verdict_label', '图像取证'))}</title>
<style>
:root{{--paper:#f1eee6;--card:#fbf9f3;--ink:#15261f;--muted:#64756c;--line:#dcd6ca;--forest:#142820;--lime:#c5ef78;--accent:{accent};}}
*{{box-sizing:border-box}} body{{margin:0;background:var(--paper);color:var(--ink);font-family:"Segoe UI","Microsoft YaHei UI","PingFang SC",sans-serif;line-height:1.6}}
.wrap{{width:min(1160px,calc(100% - 48px));margin:0 auto;padding:34px 0 60px}}
.top{{display:flex;justify-content:space-between;align-items:center;gap:20px;margin-bottom:24px}}
.brand{{display:flex;align-items:center;gap:12px;font-weight:700;letter-spacing:.02em}} .brand-mark{{width:38px;height:38px;border-radius:12px;background:var(--forest);color:var(--lime);display:grid;place-items:center;font-family:Georgia,serif;font-size:23px}}
.brand small{{display:block;font-weight:500;color:var(--muted);font-size:11px;letter-spacing:.16em;text-transform:uppercase}}
.top-meta{{font-size:12px;color:var(--muted);text-align:right}}
.hero{{background:var(--forest);color:#f5f1e7;border-radius:26px;padding:40px 44px;display:grid;grid-template-columns:1.5fr 1fr;gap:34px;position:relative;overflow:hidden}}
.hero:after{{content:"";position:absolute;width:360px;height:360px;border-radius:50%;background:radial-gradient(circle,rgba(197,239,120,.14),transparent 68%);right:-90px;top:-130px;pointer-events:none}}
.kicker,.eyebrow{{font-size:11px;letter-spacing:.16em;text-transform:uppercase;color:var(--muted);font-weight:700}}
.hero .kicker{{color:#a8c4b6}} .hero h1{{font-family:Georgia,"Songti SC","STSong",serif;font-weight:600;font-size:clamp(31px,4.2vw,52px);line-height:1.18;margin:12px 0 16px;letter-spacing:-.02em}}
.hero-summary{{font-size:16px;line-height:1.8;color:#d8e1d9;max-width:680px;margin:0 0 22px}}
.chips{{display:flex;flex-wrap:wrap;gap:9px}} .chip{{font-size:12px;border:1px solid #486258;border-radius:99px;padding:5px 12px;color:#e7efdf;background:rgba(255,255,255,.045)}}
.chip.warn{{border-color:#d69a6e;color:#ffd8bd}} .score-side{{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:16px;position:relative;z-index:1}}
.dial{{--p:{percent_display};--tone:{accent};width:224px;height:224px;border-radius:50%;background:conic-gradient(var(--tone) calc(var(--p)*1%),#30443c 0);display:grid;place-items:center;transform:rotate(-32deg)}}
.dial-inner{{transform:rotate(32deg);width:178px;height:178px;border-radius:50%;background:#142820;display:flex;flex-direction:column;align-items:center;justify-content:center}}
.dial-inner strong{{font-family:Georgia,serif;font-size:67px;line-height:1;font-weight:500;letter-spacing:-.05em}} .dial-inner strong small{{font-size:23px;letter-spacing:0;color:#a8c4b6}}
.score-caption{{font-size:12px;letter-spacing:.08em;color:#b5c6bb;text-align:center}} .score-caption b{{color:#f5f1e7;display:block;font-size:13px;letter-spacing:.03em}}
.section{{margin-top:38px}} .section-head{{display:flex;justify-content:space-between;align-items:flex-end;margin-bottom:14px;gap:16px}}
.section-head h2{{font-family:Georgia,"Songti SC",serif;font-weight:600;font-size:25px;margin:3px 0 0}} .section-note{{color:var(--muted);font-size:12px}}
.overview-grid{{display:grid;grid-template-columns:.8fr 1.2fr;gap:18px}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:20px}}
.sample{{display:flex;gap:18px;align-items:center}} .preview{{width:148px;height:148px;object-fit:cover;border-radius:12px;background:#ddd;display:block;flex:none}} .preview-empty{{width:148px;height:148px;display:grid;place-items:center;background:#e2ded4;border-radius:12px;color:var(--muted);flex:none}}
.sample h3{{margin:0 0 5px;font-size:15px;word-break:break-all}} .file-meta{{color:var(--muted);font-size:12px;margin:0 0 8px}} .hash{{font-family:Consolas,monospace;font-size:11px;background:#e9e4d8;border-radius:6px;padding:4px 7px;display:inline-block;overflow-wrap:anywhere;max-width:100%}}
.signal-list{{list-style:none;margin:12px 0 0;padding:0;display:flex;flex-direction:column;gap:8px}} .signal-list li{{display:flex;gap:10px;align-items:flex-start;background:#f2eee4;border-radius:10px;padding:10px 12px}}
.signal-code{{font-family:Consolas,monospace;font-size:10px;background:#e3ded1;color:#53665c;border-radius:5px;padding:3px 5px;white-space:nowrap}} .signal-list b{{display:block;font-size:13px;line-height:1.5}} .signal-list small{{display:block;color:var(--muted);font-size:11px;overflow-wrap:anywhere}}
.group-grid{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}} .group-card{{background:var(--card);border:1px solid var(--line);border-radius:15px;padding:16px}} .group-card.off{{opacity:.56}}
.group-head{{display:flex;justify-content:space-between;gap:8px;font-size:13px;font-weight:600}} .group-head b{{font-family:Georgia,serif;font-size:20px}} .bar{{height:6px;border-radius:99px;background:#e6e0d4;margin:12px 0 9px;overflow:hidden}} .bar i{{display:block;height:100%;border-radius:99px}}
.group-note{{color:var(--muted);font-size:11px;line-height:1.5}}
.engine-grid{{display:grid;grid-template-columns:1fr 1fr;gap:14px}} .engine{{background:var(--card);border:1px solid var(--line);border-radius:17px;padding:19px 20px;break-inside:avoid}}
.engine.skipped{{opacity:.55}} .engine.pending{{border-style:dashed;background:#faf5e9}} .engine.error{{border-color:#e7c8b9;background:#fff8f1}} .engine-head{{display:flex;justify-content:space-between;gap:16px;align-items:flex-start}}
.engine h3{{font-size:17px;margin:3px 0 0;font-weight:650}} .engine-score{{font-family:Georgia,serif;font-size:27px;white-space:nowrap;line-height:1.15}} .engine-score.ai{{color:#b94e2d}} .engine-score.human{{color:#166c5b}} .engine-score.neutral{{color:#84744f}} .engine-score.na{{font-family:"Segoe UI","Microsoft YaHei UI",sans-serif;font-size:13px;color:var(--muted);padding-top:6px}}
.engine-summary{{font-size:13px;color:#43574d;margin:12px 0 0}} .findings{{margin:10px 0 0;padding-left:18px;font-size:12px;color:#33483d}} .findings li{{margin:3px 0}}
.alternative{{font-size:12px;background:#f1ece0;border-radius:8px;padding:8px 10px;color:#56665c;margin:11px 0 0}}
.engine-foot{{display:flex;justify-content:space-between;gap:12px;border-top:1px solid #e9e4d9;margin-top:14px;padding-top:11px;color:var(--muted);font-size:11px;flex-wrap:wrap}}
.error-detail{{font-family:Consolas,monospace;font-size:11px;color:#8a6047;overflow-wrap:anywhere;margin:6px 0 0}}
details.raw{{margin-top:10px}} details summary{{cursor:pointer;color:#51655a;font-size:11px}} details pre{{font-family:Consolas,monospace;font-size:11px;white-space:pre-wrap;word-break:break-word;background:#f0ece2;border-radius:9px;padding:12px;max-height:300px;overflow:auto;line-height:1.55}}
.c2pa-chips{{display:flex;flex-wrap:wrap;gap:7px;margin-bottom:15px}} .c2pa-chip{{font-size:11px;border-radius:99px;padding:4px 10px;background:#ede8dc;color:#5f6e64;border:1px solid #ddd5c7}} .c2pa-chip.ok{{background:#e2f1e8;color:#176b58;border-color:#bcdcc9}} .c2pa-chip.bad{{background:#fbe3d7;color:#a6472a;border-color:#e7c1ac}} .c2pa-chip.warn{{background:#fbf0d8;color:#8b6529;border-color:#ead5a7}}
.c2pa-top{{display:grid;grid-template-columns:1.15fr 1fr;gap:22px;align-items:start}} .c2pa-top h3{{margin:3px 0 5px;font-size:19px}} .c2pa-generator{{margin:0;color:#485d50;font-size:13px}} .c2pa-types{{display:flex;flex-wrap:wrap;gap:6px;margin:7px 0}} .c2pa-type{{font-size:11px;background:#e9f0e8;color:#285344;border-radius:6px;padding:3px 7px;overflow-wrap:anywhere}} .c2pa-muted{{color:#7a887e;font-size:11px}} .c2pa-sub{{margin-top:17px;padding-top:13px;border-top:1px solid #e8e2d6}}
.c2pa-table{{width:100%;border-collapse:collapse;margin-top:7px;font-size:12px}} .c2pa-table th{{text-align:left;color:#7a887e;font-size:10px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;padding:5px 10px 5px 0;border-bottom:1px solid #e4ded1}} .c2pa-table td{{vertical-align:top;padding:8px 10px 8px 0;border-bottom:1px solid #eee9df;color:#3d5247;overflow-wrap:anywhere}} .c2pa-code{{font-family:Consolas,monospace;font-size:10px;color:#849187}} .c2pa-ingredients{{margin:5px 0 0;font-size:12px;color:#42594d}} .c2pa-failures{{margin-top:15px;background:#fbf2e5;border:1px solid #ecd5b4;border-radius:9px;padding:9px 13px;color:#765a34;font-size:11px}} .c2pa-failures ul{{margin:4px 0 0;padding-left:18px}} .c2pa-failures code{{font-family:Consolas,monospace;font-size:10px}}
@media(max-width:700px){{.c2pa-top{{grid-template-columns:1fr}}}}
.notice{{border-left:3px solid var(--accent);padding:11px 16px;background:#f9f5eb;border-radius:0 11px 11px 0;color:#596a5f;font-size:12px;margin-top:22px}}
.foot{{display:flex;justify-content:space-between;gap:18px;color:var(--muted);font-size:11px;margin-top:30px;flex-wrap:wrap}}
@media(max-width:860px){{.hero{{grid-template-columns:1fr;padding:28px}} .score-side{{align-items:flex-start}} .overview-grid{{grid-template-columns:1fr}} .group-grid{{grid-template-columns:1fr 1fr}} .engine-grid{{grid-template-columns:1fr}}}}
@media(max-width:500px){{.wrap{{width:calc(100% - 26px)}} .top{{align-items:flex-start}} .top-meta{{font-size:10px}} .hero{{padding:25px 22px}} .sample{{align-items:flex-start}} .preview,.preview-empty{{width:105px;height:105px}} .dial{{width:185px;height:185px}} .dial-inner{{width:147px;height:147px}} .dial-inner strong{{font-size:55px}}}}
@media print{{body{{background:#fff}} .wrap{{width:100%;padding:0}} details:not([open])>*:not(summary){{display:block}}}}
</style>
</head>
<body>
<div class="wrap">
  <header class="top">
    <div class="brand"><span class="brand-mark">A</span><span>AIDetector<small>Image generation forensics</small></span></div>
    <div class="top-meta">报告版本 {_esc(report.get('schema_version', '1.0'))} · 工具 v{_esc(tool.get('version', VERSION))}<br>{_esc(report.get('finished_at', ''))} · {_esc(mode_label)}模式</div>
  </header>

  <section class="hero">
    <div>
      <div class="kicker">Assessment · 综合评估</div>
      <h1>{_esc(assessment.get('verdict_label', '证据不足'))}</h1>
      <p class="hero-summary">{_esc(assessment.get('summary', ''))}</p>
      <div class="chips">
        <span class="chip">证据一致性：{_esc(confidence)}</span>
        <span class="chip">有效来源 {_esc(assessment.get('informative_engines', 0))} / {_esc(assessment.get('requested_engines', 0))}</span>
        {f'<span class="chip warn">{failed} 个来源不可用 · 部分结果</span>' if failed else '<span class="chip">启用来源均已完成</span>'}
      </div>
    </div>
    <div class="score-side">
      <div class="dial"><div class="dial-inner"><strong>{percent if percent is not None else '—'}<small>{'%' if percent is not None else ''}</small></strong></div></div>
      <div class="score-caption"><b>AI 生成可能性</b>启发式加权指数 · 非作者概率认证</div>
    </div>
  </section>

  <section class="section">
    <div class="section-head"><div><div class="kicker">Input & provenance</div><h2>样本与来源线索</h2></div><div class="section-note">SHA-256 前 16 位：{_esc(str(image.get('sha256', ''))[:16])}</div></div>
    <div class="overview-grid">
      <div class="card sample">{preview_html}<div><h3>{_esc(image.get('filename', ''))}</h3><p class="file-meta">{image_line}</p><span class="hash">SHA-256 {_esc(image.get('sha256', ''))}</span></div></div>
      <div class="card"><div class="eyebrow">Metadata signals</div><ul class="signal-list">{signal_html}</ul></div>
    </div>
  </section>
{c2pa_section}

  <section class="section">
    <div class="section-head"><div><div class="kicker">Evidence families</div><h2>四类证据的贡献</h2></div><div class="section-note">组内先加权，再按证据族融合 · 可用组权重重新归一化</div></div>
    <div class="group-grid">{''.join(group_cards)}</div>
    <div class="notice">{_esc(assessment.get('method_note', ''))} 当前有效权重覆盖 <b>{coverage * 100:.0f}%</b>，有效来源一致度 <b>{(agreement or 0) * 100:.0f}%</b>。</div>
  </section>

  <section class="section">
    <div class="section-head"><div><div class="kicker">Evidence chain</div><h2>逐个引擎的结果</h2></div><div class="section-note">失败或未启用的来源不会填充为 0 分；它们不参与融合</div></div>
    <div class="engine-grid">{cards}</div>
  </section>

  <section class="section">
    <div class="section-head"><div><div class="kicker">Limitations</div><h2>如何正确解读</h2></div></div>
    <div class="card"><p style="margin:0;font-size:13px;color:#445a4e">{_esc(report.get('disclaimer', ''))}</p>
    <p style="margin:10px 0 0;font-size:12px;color:#6a796e">元数据是文件自述而非事实：相机 EXIF 可以被复制，AI 来源标记也可能由编辑软件或生成器写入或伪造。视觉大模型的自报概率同样可能受压缩、分辨率、审美风格和提示偏差影响。未发现 AI 证据不等同于真实拍摄；真实照片也可能被局部 AI 编辑。</p></div>
  </section>

  <section class="section">
    <details class="raw"><summary>查看完整机器可读报告（JSON）</summary><pre>{_esc(raw_json)}</pre></details>
  </section>
  <footer class="foot"><span>AIDetector · 本地多源图像生成检测工作台</span><span>生成时间 {_esc(report.get('finished_at', ''))} · 耗时 {_esc(round(report.get('duration_ms', 0) / 1000, 2))} 秒</span></footer>
</div>
</body>
</html>
"""
    return html_doc


def save_report(
    report: dict,
    json_path: str | Path,
    *,
    html_path: str | Path | None = None,
    image_path: str | None = None,
) -> tuple[Path, Path | None]:
    json_target = Path(json_path)
    json_target.parent.mkdir(parents=True, exist_ok=True)
    with json_target.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")
    html_target: Path | None = None
    if html_path is not None:
        html_target = Path(html_path)
        html_target.parent.mkdir(parents=True, exist_ok=True)
        html_target.write_text(render_html_report(report, image_path=image_path), encoding="utf-8", newline="\n")
    return json_target, html_target


class _Colors:
    RESET = "\033[0m"
    DIM = "\033[2m"
    BOLD = "\033[1m"
    GREEN = "\033[92m"
    RED = "\033[91m"
    YELLOW = "\033[93m"
    CYAN = "\033[96m"
    WHITE = "\033[97m"


def format_terminal_summary(
    report: dict,
    *,
    json_path: str | Path | None = None,
    html_path: str | Path | None = None,
    color: bool | None = None,
    verbose: bool = True,
) -> str:
    use_color = bool(sys.stdout.isatty()) if color is None else color

    def c(text: str, code: str) -> str:
        return f"{code}{text}{_Colors.RESET}" if use_color else text

    assessment = report.get("assessment", {})
    tone = assessment.get("tone", "neutral")
    score = assessment.get("percent")
    score_color = {"ai": _Colors.RED, "warn": _Colors.YELLOW, "human": _Colors.GREEN}.get(tone, _Colors.CYAN)
    lines: list[str] = []
    tool = report.get("tool", {})
    lines.append("")
    lines.append(c("AIDetector", _Colors.BOLD + _Colors.CYAN) + f"  v{tool.get('version', VERSION)}  ·  {tool.get('mode_label', tool.get('mode', '自定义'))}模式  ·  {report.get('duration_ms', 0) / 1000:.1f} 秒" + ("  ·  部分结果" if report.get("partial") else ""))
    lines.append(c("─" * 68, _Colors.DIM))
    score_text = f"{score}%" if score is not None else "—"
    lines.append(c(score_text, _Colors.BOLD + score_color) + "  " + c(str(assessment.get("verdict_label", "")), _Colors.BOLD + _Colors.WHITE))
    lines.append("  " + str(assessment.get("summary", "")))
    agree = assessment.get("agreement")
    coverage = assessment.get("coverage")
    lines.append(c(f"  证据一致性：{assessment.get('confidence_label', '')}  ·  有效来源 {assessment.get('informative_engines', 0)}/{assessment.get('requested_engines', 0)}  ·  方向一致度 {(agree or 0) * 100:.0f}%  ·  覆盖率 {(coverage or 0) * 100:.0f}%", _Colors.DIM))
    lines.append("")
    lines.append(c("证据族", _Colors.BOLD))
    for gid in GROUP_ORDER:
        group = report.get("aggregation", {}).get("groups", {}).get(gid, {})
        if group.get("available"):
            p = group.get("probability")
            lines.append(f"  {GROUP_LABELS.get(gid, gid):<8} {p * 100:5.1f}%  {c('有效权重占 ' + str(round((group.get('normalized_weight') or 0) * 100)) + '%', _Colors.DIM)}")
        else:
            lines.append(f"  {GROUP_LABELS.get(gid, gid):<8}   —   {c('无可用信号，不参与融合', _Colors.DIM)}")
    lines.append("")
    lines.append(c("各来源", _Colors.BOLD))
    for engine in report.get("engines", []):
        status = engine.get("status")
        if status == "skipped":
            if verbose:
                lines.append(c(f"  · {engine.get('name', ''):<22} 未启用", _Colors.DIM))
            continue
        name = engine.get("name", engine.get("id", ""))
        if status == "ok":
            if engine.get("ai_probability") is None:
                mark, value = "○", "中性"
            else:
                p = float(engine["ai_probability"])
                mark = "✓"
                value = f"{p * 100:5.1f}%"
            lines.append(f"  {c(mark, _Colors.GREEN)} {name:<24} {value:>7}  {c(str(round(engine.get('latency_ms', 0) / 1000, 2)) + 's', _Colors.DIM)}")
            if verbose:
                lines.append(c(f"      {engine.get('summary', '')[:132]}", _Colors.DIM))
        else:
            error = engine.get("error") or {}
            lines.append(f"  {c('✕', _Colors.RED)} {name:<24} {c('不可用', _Colors.RED)}  {c(str(round(engine.get('latency_ms', 0) / 1000, 2)) + 's', _Colors.DIM)}")
            lines.append(c(f"      {error.get('message', '该来源不可用。')}", _Colors.DIM))
    lines.append("")
    meta = (report.get("metadata") or {}).get("evidence", {})
    lines.append("元数据：" + str((report.get("metadata") or {}).get("summary", "—")))
    c2pa_fields = ((report.get("metadata") or {}).get("fields") or {}).get("c2pa") or {}
    for c2pa_line in c2pa_display_lines(c2pa_fields):
        lines.append("  " + c2pa_line)
    lines.append(c("提示：" + str(report.get("disclaimer", "")), _Colors.DIM))
    if json_path:
        lines.append("")
        lines.append(f"JSON  {json_path}")
    if html_path:
        lines.append(f"HTML  {html_path}")
    return "\n".join(lines) + "\n"
