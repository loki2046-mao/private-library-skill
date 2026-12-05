#!/usr/bin/env python3
"""
私人图书馆 · 可插拔高精度 OCR / PDF 版面解析适配层（零第三方依赖）

设计原则：
  1. 默认本地优先、零强制依赖：不安装任何重型模型包也能正常运行基础管线。
  2. 自动探测已装高精度本地引擎，按推荐优先级路由：
       - MinerU (mineru)       : 中文与社科/学术 PDF 版面解析首选，纯本机运行
       - Marker (marker_single): Apple Silicon MPS/CPU 轻量高速首选，纯本机运行
       - Apple Vision (macOS)  : 本机零安装兜底（调用同目录 .tools/pdf-ocr）
  3. 可选云端高精 API（严格显式开启，绝不静默上传）：
       - Mistral Document AI OCR (mistral): 仅当显式指定 engine="mistral" 且配置 MISTRAL_API_KEY 时启用，
         纯 Python 标准库调用，原生剥离页眉/页脚并输出结构化 Markdown。

用法：
  python3 ocr_backend.py --check                   # 检测本机可用 OCR 引擎
  python3 ocr_backend.py book.pdf --engine auto    # 测试解析单本 PDF 并打印摘要
"""

import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SYS_DIR = Path(__file__).resolve().parent

# 常见 macOS / Linux / 用户级可执行目录（优先本库内置独立虚拟环境 .ocr-venv，兼容 launchd 精简 PATH）
EXTRA_BIN_DIRS = (
    str(SYS_DIR / ".ocr-venv" / "bin"),
    "/opt/homebrew/bin",
    "/usr/local/bin",
    os.path.expanduser("~/.local/bin"),
    os.path.expanduser("~/miniforge3/bin"),
    os.path.expanduser("~/miniconda3/bin"),
)


def _find_cmd(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    for d in EXTRA_BIN_DIRS:
        cand = Path(d) / name
        if cand.exists() and os.access(cand, os.X_OK):
            return str(cand)
    return ""


def detect_available_engines() -> Dict[str, dict]:
    """探测本机可用的 OCR / PDF 版面解析引擎。"""
    mineru_bin = _find_cmd("mineru")
    marker_bin = _find_cmd("marker_single")
    vision_bin = SYS_DIR / ".tools" / "pdf-ocr"
    has_vision = sys.platform == "darwin" and vision_bin.exists() and os.access(vision_bin, os.X_OK)
    has_mistral_key = bool(os.environ.get("MISTRAL_API_KEY", "").strip())

    return {
        "mineru": {
            "available": bool(mineru_bin),
            "path": mineru_bin,
            "local": True,
            "label": "MinerU（中文/学术 PDF 版面解析首选，纯本机）",
        },
        "marker": {
            "available": bool(marker_bin),
            "path": marker_bin,
            "local": True,
            "label": "Marker（Apple Silicon / CPU 高速版面解析，纯本机）",
        },
        "vision": {
            "available": has_vision,
            "path": str(vision_bin) if has_vision else "",
            "local": True,
            "label": "macOS Apple Vision（零安装系统原生 OCR，纯本机）",
        },
        "mistral": {
            "available": has_mistral_key,
            "path": "https://api.mistral.ai/v1/ocr",
            "local": False,
            "label": "Mistral Document AI OCR（云端 API，需显式开启并配置 MISTRAL_API_KEY）",
        },
    }


def resolve_engine(requested: str = "auto") -> Optional[str]:
    """根据用户偏好或环境变量选择可用引擎。auto 模式严格只选本机引擎，绝不静默上传云端。"""
    req = (requested or "auto").strip().lower()
    if req in ("none", "off", "false", "0"):
        return None
    avail = detect_available_engines()
    if req != "auto":
        if req in avail and avail[req]["available"]:
            return req
        return None
    for name in ("mineru", "marker", "vision"):
        if avail[name]["available"]:
            return name
    return None


def _run_mineru(pdf_path: Path, bin_path: str) -> Tuple[str, str]:
    """调用本机 MinerU 将 PDF 转为结构化 Markdown（严格本机，不带 --remote）。"""
    with tempfile.TemporaryDirectory(prefix="loki_mineru_") as tmpdir:
        cmd = [bin_path, "-p", str(pdf_path), "-o", tmpdir, "-m", "auto", "-l", "ch", "-b", "pipeline"]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        if proc.returncode != 0:
            raise RuntimeError("MinerU 本地 pipeline 解析失败；请核对已安装版本及模型配置")
        md_files = sorted(Path(tmpdir).rglob("*.md"), key=lambda p: p.stat().st_size, reverse=True)
        if not md_files:
            raise RuntimeError("MinerU 未产出 Markdown 文件")
        return md_files[0].read_text(encoding="utf-8", errors="ignore"), "PDF (MinerU 本地版面解析)"


def _run_marker(pdf_path: Path, bin_path: str) -> Tuple[str, str]:
    """调用本机 Marker 将 PDF 转为结构化 Markdown。"""
    with tempfile.TemporaryDirectory(prefix="loki_marker_") as tmpdir:
        cmd = [bin_path, str(pdf_path), "--output_dir", tmpdir, "--output_format", "markdown"]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        if proc.returncode != 0:
            raise RuntimeError(f"Marker 解析失败：{proc.stderr.strip()[:260]}")
        md_files = sorted(Path(tmpdir).rglob("*.md"), key=lambda p: p.stat().st_size, reverse=True)
        if not md_files:
            raise RuntimeError("Marker 未产出 Markdown 文件")
        return md_files[0].read_text(encoding="utf-8", errors="ignore"), "PDF (Marker 本地版面解析)"


def _run_apple_vision(pdf_path: Path, bin_path: str) -> Tuple[List[str], str]:
    """调用本机 macOS Apple Vision OCR（.tools/pdf-ocr）逐页提取文字。"""
    with tempfile.TemporaryDirectory(prefix="loki_vision_") as tmpdir:
        cmd = [bin_path, str(pdf_path), tmpdir, "999999", "--force"]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        if proc.returncode != 0:
            raise RuntimeError(f"macOS Vision OCR 失败：{proc.stderr.strip()[:260]}")
        json_files = sorted(Path(tmpdir).glob("*.json"))
        if not json_files:
            raise RuntimeError("macOS Vision OCR 未产出页面 JSON")
        pages: List[str] = []
        for jf in json_files:
            try:
                data = json.loads(jf.read_text(encoding="utf-8"))
                pages.append(str(data.get("text", "") or ""))
            except Exception:
                pages.append("")
        return pages, "PDF (macOS Vision OCR)"


def _run_mistral_ocr(pdf_path: Path) -> Tuple[List[str], str]:
    """显式调用 Mistral Document AI OCR API（零第三方依赖，需 MISTRAL_API_KEY）。"""
    api_key = os.environ.get("MISTRAL_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("未设置 MISTRAL_API_KEY 环境变量")
    size_mb = pdf_path.stat().st_size / (1024 * 1024)
    if size_mb > 48:
        raise RuntimeError(f"PDF 体积 {size_mb:.1f} MB 超过单次直传上限，建议改用本机 MinerU / Marker")
    b64 = base64.b64encode(pdf_path.read_bytes()).decode("ascii")
    payload = json.dumps({
        "model": os.environ.get("MISTRAL_OCR_MODEL", "mistral-ocr-latest"),
        "document": {
            "type": "document_url",
            "document_url": f"data:application/pdf;base64,{b64}",
        },
        "include_image_base64": False,
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://api.mistral.ai/v1/ocr",
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        result = json.loads(resp.read().decode("utf-8"))
    pages = [str(p.get("markdown", "") or "") for p in result.get("pages", [])]
    if not pages:
        raise RuntimeError("Mistral OCR 未返回任何页面文本")
    return pages, "PDF (Mistral OCR API)"


def split_markdown_by_headings(md_text: str, fallback_title: str = "正文") -> List[Tuple[str, str]]:
    """将 MinerU / Marker 输出的整本 Markdown 按一级/二级章节标题无损切分为章节列表。"""
    lines = md_text.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    chapter_re = re.compile(
        r"^#{1,2}\s+(.+)$"
    )
    hits = []
    for i, ln in enumerate(lines):
        m = chapter_re.match(ln.strip())
        if m:
            title = m.group(1).strip()
            if title and len(title) <= 80:
                hits.append((i, title))
    if len(hits) >= 2:
        chapters: List[Tuple[str, str]] = []
        if hits[0][0] > 0:
            pre = "\n".join(lines[: hits[0][0]]).strip()
            if pre:
                chapters.append(("卷首", pre))
        for idx, (start, heading) in enumerate(hits):
            end = hits[idx + 1][0] if idx + 1 < len(hits) else len(lines)
            body = "\n".join(lines[start + 1 : end]).strip()
            if body:
                chapters.append((heading, body))
        if chapters:
            return chapters
    # 若标题层级稀少，返回单块交由上层按自然段切分
    return [(fallback_title, md_text.strip())]


def ocr_pdf(pdf_path: Path, engine: str = "auto") -> dict:
    """
    执行 PDF 高精度 OCR / 版面解析。
    返回统一字典：
      - mode: "markdown"（已自带版面结构，来自 MinerU/Marker）或 "pages"（逐页文本，来自 Vision/Mistral）
      - content: str（mode=="markdown"）或 List[str]（mode=="pages"）
      - source_format: str
      - engine: str
    """
    chosen = resolve_engine(engine)
    if not chosen:
        raise RuntimeError(
            "未检测到可用的 OCR 引擎。推荐任选其一安装：\n"
            "  1) MinerU（中文/学术 PDF 推荐，纯本机）: pip install -U mineru\n"
            "  2) Marker（Apple Silicon 轻量高速，纯本机）: pip install marker-pdf\n"
            "  3) Mistral OCR API（免本机模型）: 设置 MISTRAL_API_KEY 并传入 --ocr mistral"
        )
    avail = detect_available_engines()
    if chosen == "mineru":
        md, fmt = _run_mineru(pdf_path, avail["mineru"]["path"])
        return {"mode": "markdown", "content": md, "source_format": fmt, "engine": "mineru"}
    if chosen == "marker":
        md, fmt = _run_marker(pdf_path, avail["marker"]["path"])
        return {"mode": "markdown", "content": md, "source_format": fmt, "engine": "marker"}
    if chosen == "vision":
        pages, fmt = _run_apple_vision(pdf_path, avail["vision"]["path"])
        return {"mode": "pages", "content": pages, "source_format": fmt, "engine": "vision"}
    if chosen == "mistral":
        pages, fmt = _run_mistral_ocr(pdf_path)
        return {"mode": "pages", "content": pages, "source_format": fmt, "engine": "mistral"}
    raise RuntimeError(f"不支持的 OCR 引擎：{chosen}")


def main() -> int:
    parser = argparse.ArgumentParser(description="私人图书馆可插拔 OCR 引擎检测与单本测试工具")
    parser.add_argument("pdf", nargs="?", help="可选：测试解析的单本 PDF 路径")
    parser.add_argument("--check", action="store_true", help="查看本机可用 OCR 引擎")
    parser.add_argument("--engine", default="auto", choices=["auto", "mineru", "marker", "vision", "mistral"], help="指定 OCR 引擎")
    args = parser.parse_args()

    if args.check or not args.pdf:
        avail = detect_available_engines()
        chosen = resolve_engine(args.engine)
        print("本机 OCR 引擎探测结果：")
        for name, info in avail.items():
            mark = "✅ 可用" if info["available"] else "⬜ 未配置"
            print(f"  - {name:8s} {mark}｜{info['label']}")
        print(f"\n当前默认路由（engine={args.engine}）：{chosen or '无（将提示安装 MinerU / Marker 或使用系统原生工具）'}")
        return 0

    res = ocr_pdf(Path(args.pdf).expanduser().resolve(), engine=args.engine)
    if res["mode"] == "markdown":
        chaps = split_markdown_by_headings(res["content"])
        print(f"[OK] {res['source_format']} -> {len(chaps)} 章 / {len(res['content'])} 字符")
    else:
        total = sum(len(p) for p in res["content"])
        print(f"[OK] {res['source_format']} -> {len(res['content'])} 页 / {total} 字符")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
