"""Command-line entry points: scan, gui, doctor, install-models."""
from __future__ import annotations

import argparse
import ctypes
import importlib
import json
import os
import platform
import sys
import time
from pathlib import Path

from . import __version__
from .config import (
    APP_ROOT,
    ENGINE_ORDER,
    PRESETS,
    VERSION,
    VISION_SLOT_IDS,
    VISION_SLOT_LABELS,
    api_key_source,
    engine_metadata,
    load_settings,
    read_api_key,
)
from .errors import AIDetectorError, InputError
from .model_store import download_models, verify_models
from .net import build_session, mask_proxy, resolve_proxy, short_error_text
from .orchestrator import REMOTE_ENGINES, default_report_paths, resolve_requested_engines, scan_image
from .reporting import format_terminal_summary, save_report


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _parse_engine_list(value: str | None) -> list[str] | None:
    if not value:
        return None
    parts = [part.strip().lower() for part in value.replace(";", ",").split(",") if part.strip()]
    if not parts:
        raise InputError("no_engines", "--engines 不能为空。")
    return parts


def _color(text: str, code: str, enabled: bool) -> str:
    return f"{code}{text}\033[0m" if enabled else text


def cmd_scan(args: argparse.Namespace) -> int:
    _configure_stdio()
    settings = load_settings(args.config)
    explicit = _parse_engine_list(args.engines)
    requested, _resolved_mode = resolve_requested_engines(args.mode, explicit)
    interactive_color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    remote_names = [eid for eid in requested if eid in REMOTE_ENGINES]
    if remote_names and not args.quiet:
        print("隐私提示：本次会把图片像素发送给以下联网来源：")
        print("  " + "、".join(str(engine_metadata(eid, settings)["name"]) for eid in remote_names))
        print("  API Key 只发送给对应 API；元数据与本地模型始终在本机分析。加 --mode offline 可完全离线。\n")
    finished = 0

    def on_progress(event: dict) -> None:
        nonlocal finished
        if args.quiet:
            return
        if event.get("type") == "partial_report":
            snapshot = event.get("report") or {}
            snapshot_assessment = snapshot.get("assessment") or {}
            progress = snapshot.get("progress") or {}
            print(
                f"  ↻ 阶段结果 {progress.get('completed', '?')}/{progress.get('total', '?')}："
                f"{snapshot_assessment.get('percent', '—')}% · {snapshot_assessment.get('verdict_label', '—')}"
                "（其余来源返回后自动更新）",
                flush=True,
            )
            return
        if event.get("type") != "engine_finished":
            return
        finished += 1
        total = event.get("total", len(requested))
        name = event.get("name", event.get("engine", ""))
        if event.get("status") == "ok":
            p = event.get("ai_probability")
            score = f"{p * 100:5.1f}%" if p is not None else "  中性"
            mark = _color("✓", "\033[92m", interactive_color)
        else:
            score = "不可用"
            mark = _color("✕", "\033[91m", interactive_color)
        print(f"  [{finished}/{total}] {mark} {name:<24} {score:>8}  {event.get('latency_ms', 0) / 1000:5.2f}s", flush=True)

    report = scan_image(
        args.image,
        settings,
        mode=args.mode,
        engine_ids=explicit,
        proxy_override=args.proxy,
        progress=on_progress,
    )
    json_path: Path | None = None
    html_path: Path | None = None
    if not args.no_save:
        if args.out:
            json_path = Path(args.out).expanduser()
            if not json_path.suffix:
                json_path = json_path.with_suffix(".json")
            if not args.no_html:
                html_path = json_path.with_suffix(".html")
        else:
            json_path, html_path = default_report_paths(args.image, settings)
            if args.no_html:
                html_path = None
        json_path, html_path = save_report(report, json_path, html_path=html_path if not args.no_html else None, image_path=args.image)
    print(format_terminal_summary(report, json_path=json_path, html_path=html_path, verbose=not args.quiet))
    if args.print_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def cmd_gui(args: argparse.Namespace) -> int:
    try:
        from .gui import launch_gui
    except ImportError as exc:
        print(f"无法启动图形界面：缺少 PyQt5。请先运行 python -m pip install PyQt5。\n{exc}", file=sys.stderr)
        return 2
    launch_gui(initial_image=args.image)
    return 0


def _total_memory_gib() -> float | None:
    try:
        if os.name == "nt":
            amount = ctypes.c_ulonglong()
            if ctypes.windll.kernel32.GetPhysicallyInstalledSystemMemory(ctypes.byref(amount)):
                return round(amount.value / 1024 / 1024, 1)
        elif hasattr(os, "sysconf"):
            return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024**3, 1)
    except Exception:
        pass
    return None


def _get_json(session, url: str, timeout=(6, 12), headers: dict | None = None):
    try:
        response = session.get(url, headers=headers or {}, timeout=timeout)
        data = None
        try:
            data = response.json()
        except Exception:
            pass
        return response.status_code, data, None
    except Exception as exc:
        return None, None, short_error_text(str(exc), 120)


def cmd_doctor(args: argparse.Namespace) -> int:
    _configure_stdio()
    settings = load_settings(args.config)
    color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    ok_mark = _color("✓", "\033[92m", color)
    bad_mark = _color("✕", "\033[91m", color)
    warn_mark = _color("!", "\033[93m", color)
    print(f"\nAIDetector {VERSION} · 环境与连接诊断\n" + "─" * 58)
    print(f"{ok_mark} 系统：{platform.system()} {platform.release()} · Python {platform.python_version()} · {os.cpu_count()} 逻辑 CPU · 约 {_total_memory_gib() or '?'} GiB 内存")
    core_ok = sys.version_info >= (3, 10)
    for module, label in (
        ("requests", "requests"), ("PIL", "Pillow"), ("numpy", "numpy"),
        ("onnxruntime", "onnxruntime"), ("c2pa", "c2pa-python（C2PA 验证）"),
        ("PyQt5", "PyQt5（GUI）"),
    ):
        try:
            imported = importlib.import_module(module)
            version = getattr(imported, "__version__", "")
            print(f"{ok_mark} 依赖：{label} {version}")
        except Exception as exc:
            print(f"{(warn_mark if module == 'PyQt5' else bad_mark)} 依赖：{label} 缺失或不兼容（{type(exc).__name__}）")
            if module != "PyQt5":
                core_ok = False
    try:
        import c2pa as _c2pa
        print(f"{ok_mark} C2PA 原生 SDK {_c2pa.sdk_version()} · 本地读取并验证；远程清单抓取已关闭")
    except Exception:
        pass
    print("\n本地模型（哈希校验）")
    try:
        checks = verify_models(settings, verify_hashes=True)
        for check in checks:
            good = check["exists"] and check["hash_ok"] is not False
            if check.get("required") and not good:
                core_ok = False
            print(f"{ok_mark if good else bad_mark} {check['model_name']} / {Path(check['file']).name}  {Path(check['file']).stat().st_size / 1048576:.1f} MiB" if check["exists"] and good else f"{bad_mark} {check['model_name']} / {Path(check['file']).name}  缺失或校验失败")
    except Exception as exc:
        core_ok = False
        print(f"{bad_mark} 模型清单或文件异常：{exc}")
    print("\n视觉模型插槽与密钥（只显示状态，不显示密钥）")
    for slot in VISION_SLOT_IDS:
        cfg = settings.get("vision_models", {}).get(slot, {})
        label = str(cfg.get("label") or VISION_SLOT_LABELS[slot])
        model = str(cfg.get("model") or "").strip()
        base = str(cfg.get("base_url") or "").strip()
        complete = bool(model and base)
        print(f"{ok_mark if complete else warn_mark} {VISION_SLOT_LABELS[slot]} [{slot}] → {model or '未配置 model'} @ {base or '未配置 base_url'}")
        key = read_api_key(settings, slot)
        source = api_key_source(settings, slot)
        print(f"  {ok_mark if key else warn_mark} {label} API Key：{'已配置' if key else '未找到'}  {('（' + str(source) + '）') if key and source else ''}")
    print("\n代理")
    proxy = resolve_proxy(settings, args.proxy)
    print(f"{ok_mark if proxy else warn_mark} 网络代理：{mask_proxy(proxy)}  （auto 会先读环境变量，再读 Windows 系统代理）")
    if not args.offline:
        print("\n网络与 API（仅连通性/模型列表检查，不上传图片）")
        session, _ = build_session(settings, args.proxy)
        try:
            code, data, err = _get_json(session, "https://wasitai.com/")
            print(f"{ok_mark if code == 200 else warn_mark} WasItAI 站点：{('HTTP ' + str(code)) if code else err}")
            code, data, err = _get_json(session, "https://app.illuminarty.ai/")
            print(f"{ok_mark if code == 200 else warn_mark} Illuminarty 站点：{('HTTP ' + str(code)) if code else err}")
            code, data, err = _get_json(session, "https://isgenai.com/health")
            isgenai_ok = code == 200 and isinstance(data, dict) and data.get("ok") is True
            print(f"{ok_mark if isgenai_ok else warn_mark} isGenAI 健康检查：{('HTTP ' + str(code)) if code else err}")
            code, data, err = _get_json(session, "https://husseinelsaadi-ai-image-detector.hf.space/gradio_api/info")
            endpoints = (data or {}).get("named_endpoints", {}) if isinstance(data, dict) else {}
            space_ok = code == 200 and "/predict" in endpoints
            print(f"{ok_mark if space_ok else warn_mark} HF Space · Hussein：{('HTTP ' + str(code)) if code else err}")
            code, data, err = _get_json(session, "https://wiltodelta-ai-image-detector.hf.space/gradio_api/info")
            endpoints = (data or {}).get("named_endpoints", {}) if isinstance(data, dict) else {}
            space_ok = code == 200 and "/classify_image" in endpoints
            print(f"{ok_mark if space_ok else warn_mark} HF Space · RAIW：{('HTTP ' + str(code)) if code else err}")
            code, data, err = _get_json(session, "https://arkiitkgp-ai-image-detector.hf.space/gradio_api/info")
            endpoints = (data or {}).get("named_endpoints", {}) if isinstance(data, dict) else {}
            space_ok = code == 200 and "/predict" in endpoints
            print(f"{ok_mark if space_ok else warn_mark} HF Space · SDXL Detector：{('HTTP ' + str(code)) if code else err}")
            code, data, err = _get_json(session, "https://huggingface.co/api/models/onnx-community/SMOGY-Ai-images-detector-ONNX")
            print(f"{ok_mark if code == 200 else warn_mark} Hugging Face 模型源：{('HTTP ' + str(code)) if code else err}")
            model_list_cache: dict[tuple[str, str], tuple] = {}
            for slot in VISION_SLOT_IDS:
                cfg = settings.get("vision_models", {}).get(slot, {})
                label = str(cfg.get("label") or VISION_SLOT_LABELS[slot])
                model = str(cfg.get("model") or "").strip()
                base = str(cfg.get("base_url") or "").strip().rstrip("/")
                if not base or not model:
                    print(f"{warn_mark} {label} API：未配置 base_url 或 model")
                    continue
                key = read_api_key(settings, slot)
                if not key:
                    print(f"{warn_mark} {label} API：未配置 Key")
                    continue
                cache_key = (base, key)
                if cache_key not in model_list_cache:
                    model_list_cache[cache_key] = _get_json(session, base + "/models", headers={"Authorization": "Bearer " + key})
                code, data, err = model_list_cache[cache_key]
                if code == 200 and isinstance(data, dict):
                    offered = {str(item.get("id")) for item in data.get("data", []) if isinstance(item, dict)}
                    if model not in offered:
                        print(f"{warn_mark} {label} API：可访问，但模型 {model} 未列出")
                    else:
                        print(f"{ok_mark} {label} API：可访问，模型 {model} 可用")
                elif code:
                    print(f"{warn_mark} {label} API：HTTP {code}")
                else:
                    print(f"{warn_mark} {label} API：{err}")
        finally:
            session.close()
    print("\n结论：" + ("本地核心可用。" if core_ok else "本地核心仍有问题，请根据上面的 ✕ 修复。"))
    if settings.get("_config_path"):
        source_labels = {
            "explicit": "显式指定",
            "local_config": "本地 config.json",
            "example_fallback": "示例回退（复制 config.example.json 为 config.json 后可自定义）",
        }
        print("配置文件：" + str(settings["_config_path"]) + "  [" + source_labels.get(settings.get("_config_source"), "配置") + "]")
    return 0 if core_ok else 1


def cmd_install_models(args: argparse.Namespace) -> int:
    _configure_stdio()
    settings = load_settings(args.config)
    print("从清单中固定的 Hugging Face 修订下载本地模型；已存在且 SHA-256 正确的文件会跳过。\n")
    started = time.perf_counter()
    errors = download_models(settings, force=args.force, proxy_override=args.proxy)
    print(f"\n耗时 {time.perf_counter() - started:.1f} 秒。")
    if errors:
        print("未完成的文件：")
        for error in errors:
            print(" - " + error)
        return 1
    for check in verify_models(settings, verify_hashes=False):
        if check.get("required") and (not check["exists"] or check["hash_ok"] is False):
            print("校验失败：" + check["file"])
            return 1
    print("本地模型已就绪。")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aidetector",
        description="AIDetector — 本地、多来源的 AI 生成图像辅助筛查工作台（CLI / PyQt5 GUI）。",
    )
    parser.add_argument("--version", action="version", version=f"AIDetector {VERSION}")
    sub = parser.add_subparsers(dest="command")

    scan = sub.add_parser("scan", help="分析一张图片并输出 JSON + 自包含 HTML 报告")
    scan.add_argument("image", help="待检测图片路径（JPEG / PNG / WebP / TIFF / BMP / GIF 等）")
    scan.add_argument("--mode", choices=list(PRESETS), default="balanced", help="offline=仅本地；balanced=默认联网（含 light 轻量视觉）；deep=增加 flagship 旗舰精查")
    scan.add_argument("--engines", help="自定义引擎，逗号分隔：" + ",".join(ENGINE_ORDER))
    scan.add_argument("--out", help="JSON 报告路径（同目录生成同名 .html；默认保存到 reports/）")
    scan.add_argument("--no-html", action="store_true", help="只写 JSON，不生成 HTML")
    scan.add_argument("--no-save", action="store_true", help="不落盘，只在终端输出")
    scan.add_argument("--print-json", action="store_true", help="在终端再次打印完整 JSON")
    scan.add_argument("--quiet", action="store_true", help="不显示逐引擎进度与逐来源说明，仅输出总览")
    scan.add_argument("--proxy", default=None, help="auto / direct / http://host:port；默认 auto")
    scan.add_argument("--config", default=None, help="可选 config.json 路径")
    scan.set_defaults(func=cmd_scan)

    gui = sub.add_parser("gui", help="打开本地桌面图形界面")
    gui.add_argument("image", nargs="?", help="可选：启动时预载的图片")
    gui.set_defaults(func=cmd_gui)

    doctor = sub.add_parser("doctor", help="检查依赖、模型哈希、密钥状态、代理与 API 连通性")
    doctor.add_argument("--offline", action="store_true", help="跳过网络连通性检查")
    doctor.add_argument("--proxy", default=None, help="auto / direct / http://host:port")
    doctor.add_argument("--config", default=None, help="可选 config.json 路径")
    doctor.set_defaults(func=cmd_doctor)

    install = sub.add_parser("install-models", help="重新下载或修复固定的本地 ONNX 模型")
    install.add_argument("--force", action="store_true", help="即使文件校验通过也重新下载")
    install.add_argument("--proxy", default=None, help="auto / direct / http://host:port")
    install.add_argument("--config", default=None, help="可选 config.json 路径")
    install.set_defaults(func=cmd_install_models)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    try:
        return int(args.func(args))
    except AIDetectorError as exc:
        _configure_stdio()
        print(f"\n错误 [{exc.code}]：{exc.message}", file=sys.stderr)
        if exc.detail:
            print(f"详情：{exc.detail}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\n已取消。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
