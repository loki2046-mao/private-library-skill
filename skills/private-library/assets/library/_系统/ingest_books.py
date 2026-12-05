#!/usr/bin/env python3
"""
私人图书馆 · 多格式电子书转译与拆章管线（零第三方依赖优先，自动适配增强引擎）

支持格式：
  - .epub  ：原生 Python（zipfile + XML + HTMLParser）按目录与 Spine 无损拆章
  - .txt   ：多编码自动识别 + 中英文正则智能切章（无章回自动按自然段分节）
  - .pdf   ：优先 fitz(PyMuPDF) / pypdf / pdftotext，默认回退 macOS 原生 PDFKit（零依赖）
  - .azw3 / .mobi / .kf8：自动调用 Calibre ebook-convert 转 EPUB 后复用同一拆章管线

目录约定：
  - 原书目录：../原书入库/   （严格只读，支持按子目录分类存放）
  - 输出目录：../书稿库/<书名>/
      ├── book.json          （书目元数据 + 原文件 mtime/size 用于增量跳过）
      ├── 001-第一章.md
      └── 002-第二章.md

用法：
  python3 ingest_books.py                     # 扫描 ../原书入库/ 增量转译新书
  python3 ingest_books.py /path/to/book.epub  # 转译指定单本电子书
  python3 ingest_books.py --force             # 强制重新转译所有原书
"""

import argparse
import html
import hashlib
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser
from pathlib import Path

SYS_DIR = Path(__file__).resolve().parent
LIB_ROOT = SYS_DIR.parent
INBOX_DIR = LIB_ROOT / "原书入库"
MANUSCRIPT_DIR = LIB_ROOT / "书稿库"

CALIBRE_EXTS = {"." + ext for ext in "azw azw3 azw4 mobi kf8 kepub fb2 fbz lit lrf pdb prc rb snb tcr txtz htmlz pml pmlz chm djvu djv docx docm odt rtf".split()}
SUPPORTED_EXTS = {".epub", ".txt", ".pdf"} | CALIBRE_EXTS
INVALID_FS_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
MULTI_BLANK_RE = re.compile(r"\n{3,}")

CHAPTER_HEADING_PATTERNS = [
    re.compile(r"^\s*(第[零一二三四五六七八九十百千万两0-9]+[卷部篇章节回讲幕]\s*[^\n]{0,40})\s*$"),
    re.compile(r"^\s*(Chapter\s+\d+[^\n]{0,60}|CHAPTER\s+\d+[^\n]{0,60})\s*$"),
    re.compile(r"^\s*(Part\s+[0-9IVX]+[^\n]{0,50}|PART\s+[0-9IVX]+[^\n]{0,50})\s*$"),
    re.compile(r"^\s*(序言|自序|前言|导言|引子|楔子|尾声|后记|跋|附录[^\n]{0,20})\s*$"),
]


def safe_filename(name: str, max_len: int = 60) -> str:
    cleaned = INVALID_FS_CHARS.sub(" ", (name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ._-")
    if not cleaned:
        cleaned = "未命名"
    return cleaned[:max_len].strip(" ._-") or "未命名"


def parse_title_author_from_stem(stem: str) -> tuple:
    """尝试从文件名提取 (书名, 作者)，如 '百年孤独 - 加西亚·马尔克斯' 或 '《百年孤独》马尔克斯'。"""
    s = stem.strip()
    m = re.match(r"^《([^》]+)》\s*[-—_·\s]*(.+)$", s)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    for sep in (" - ", " — ", "｜", "|", "__"):
        if sep in s:
            left, right = s.split(sep, 1)
            if left.strip() and right.strip():
                return left.strip(), right.strip()
    return s, "待补"


def normalize_markdown(text: str) -> str:
    lines = [ln.rstrip() for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    out = "\n".join(lines).strip()
    out = MULTI_BLANK_RE.sub("\n\n", out)
    return out


class HTMLToMarkdownParser(HTMLParser):
    """零依赖轻量 HTML -> Markdown 转换器，保留标题、段落、引用与列表。"""

    BLOCK_TAGS = {"p", "div", "section", "article", "header", "footer", "blockquote", "li", "tr", "dt", "dd"}
    HEADING_TAGS = {"h1": "#", "h2": "##", "h3": "###", "h4": "####", "h5": "#####", "h6": "######"}
    SKIP_TAGS = {"script", "style", "head", "nav", "svg", "noscript"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip_depth = 0
        self.in_blockquote = False
        self.heading_prefix = ""
        self.first_heading = ""
        self._heading_buf = []
        self._in_heading = False

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t in self.SKIP_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth > 0:
            return
        if t in self.HEADING_TAGS:
            self.parts.append(f"\n\n{self.HEADING_TAGS[t]} ")
            self._in_heading = True
            self._heading_buf = []
        elif t == "br":
            self.parts.append("\n")
        elif t == "blockquote":
            self.in_blockquote = True
            self.parts.append("\n\n> ")
        elif t == "li":
            self.parts.append("\n- ")
        elif t in self.BLOCK_TAGS:
            self.parts.append("\n\n")

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in self.SKIP_TAGS and self.skip_depth > 0:
            self.skip_depth -= 1
            return
        if self.skip_depth > 0:
            return
        if t in self.HEADING_TAGS:
            h_text = "".join(self._heading_buf).strip()
            if h_text and not self.first_heading:
                self.first_heading = h_text
            self._in_heading = False
            self._heading_buf = []
            self.parts.append("\n\n")
        elif t == "blockquote":
            self.in_blockquote = False
            self.parts.append("\n\n")
        elif t in self.BLOCK_TAGS:
            self.parts.append("\n\n")

    def handle_data(self, data):
        if self.skip_depth > 0:
            return
        if self._in_heading:
            self._heading_buf.append(data)
        cleaned = re.sub(r"[ \t\r\n]+", " ", data)
        if not cleaned.strip():
            if self.parts and not self.parts[-1].endswith((" ", "\n")):
                self.parts.append(" ")
            return
        if self.in_blockquote and self.parts and self.parts[-1].endswith("\n"):
            self.parts.append("> ")
        self.parts.append(cleaned)

    def get_markdown(self) -> tuple:
        raw = "".join(self.parts)
        raw = html.unescape(raw)
        # 清理段首多余空格
        lines = []
        for ln in raw.splitlines():
            s = ln.strip()
            if s.startswith(">"):
                lines.append("> " + s.lstrip("> ").strip())
            else:
                lines.append(s)
        md = normalize_markdown("\n".join(lines))
        return md, self.first_heading


def strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def convert_epub(epub_path: Path, source_format: str = "EPUB", reader=None) -> dict:
    """零依赖解析 EPUB，按 Spine 顺序提取正文并结合 NCX/NAV 赋予准确章节名。"""
    with (reader if reader is not None else zipfile.ZipFile(epub_path, "r")) as zf:
        names = set(zf.namelist())
        if "META-INF/container.xml" not in names:
            raise ValueError("无效 EPUB：缺少 META-INF/container.xml")

        container_xml = ET.fromstring(zf.read("META-INF/container.xml"))
        opf_rel = None
        for elem in container_xml.iter():
            if strip_ns(elem.tag) == "rootfile" and elem.attrib.get("full-path"):
                opf_rel = elem.attrib["full-path"]
                break
        if opf_rel:
            opf_rel = posixpath.normpath(urllib.parse.unquote(opf_rel))
        if not opf_rel or opf_rel not in names:
            # 某些原书 container 写错了路径；仅在唯一 OPF 时无损读取该索引。
            opf_candidates = [name for name in names if name.lower().endswith('.opf')]
            if len(opf_candidates) == 1:
                opf_rel = opf_candidates[0]
            else:
                raise ValueError("无效 EPUB：找不到唯一 OPF 索引文件")

        opf_dir = posixpath.dirname(opf_rel)
        opf_root = ET.fromstring(zf.read(opf_rel))

        title = ""
        author = ""
        publisher = ""
        language = ""
        manifest = {}
        spine_ids = []
        ncx_href = ""
        nav_href = ""

        for elem in opf_root.iter():
            t = strip_ns(elem.tag)
            if t == "title" and not title and elem.text:
                title = elem.text.strip()
            elif t == "creator" and not author and elem.text:
                author = elem.text.strip()
            elif t == "publisher" and not publisher and elem.text:
                publisher = elem.text.strip()
            elif t == "language" and not language and elem.text:
                language = elem.text.strip()
            elif t == "item":
                iid = elem.attrib.get("id", "")
                href = urllib.parse.unquote(elem.attrib.get("href", ""))
                mtype = elem.attrib.get("media-type", "")
                props = elem.attrib.get("properties", "")
                full_href = posixpath.normpath(posixpath.join(opf_dir, href)) if opf_dir else posixpath.normpath(href)
                manifest[iid] = (full_href, mtype)
                if "nav" in props.split():
                    nav_href = full_href
                if mtype == "application/x-dtbncx+xml":
                    ncx_href = full_href
            elif t == "itemref":
                idref = elem.attrib.get("idref", "")
                if idref:
                    spine_ids.append(idref)

        # 读取目录映射 (zip_path -> 章节标题)
        toc_map = {}
        if ncx_href and ncx_href in names:
            try:
                ncx_dir = posixpath.dirname(ncx_href)
                ncx_root = ET.fromstring(zf.read(ncx_href))
                for np in ncx_root.iter():
                    if strip_ns(np.tag) == "navPoint":
                        lbl, src = "", ""
                        for child in np:
                            ct = strip_ns(child.tag)
                            if ct == "navLabel":
                                for sub in child.iter():
                                    if strip_ns(sub.tag) == "text" and sub.text:
                                        lbl = sub.text.strip()
                                        break
                            elif ct == "content":
                                src = urllib.parse.unquote(child.attrib.get("src", ""))
                        if lbl and src:
                            full_src = posixpath.normpath(posixpath.join(ncx_dir, src)) if ncx_dir else posixpath.normpath(src)
                            toc_map.setdefault(full_src, lbl)
            except Exception:
                pass

        if not toc_map and nav_href and nav_href in names:
            try:
                nav_dir = posixpath.dirname(nav_href)
                nav_html = zf.read(nav_href).decode("utf-8", errors="ignore")
                for m in re.finditer(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', nav_html, re.S | re.I):
                    href = urllib.parse.unquote(m.group(1))
                    lbl = re.sub(r"<[^>]+>", "", m.group(2)).strip()
                    if lbl and href:
                        full_src = posixpath.normpath(posixpath.join(nav_dir, href)) if nav_dir else posixpath.normpath(href)
                        toc_map.setdefault(full_src, lbl)
            except Exception:
                pass

        fallback_title, fallback_author = parse_title_author_from_stem(epub_path.stem)
        title = title or fallback_title
        author = author or fallback_author

        chapters = []
        if not spine_ids:
            raise ValueError("EPUB 缺少正文 spine；不将目录或封面误作完整正文")
        for idref in spine_ids:
            if idref not in manifest:
                raise ValueError(f"EPUB 正文清单缺少条目：{idref}")
            href, mtype = manifest[idref]
            if href not in names:
                if href == nav_href:
                    continue  # NAV 是导航，不是正文；某些原书的导航文件路径有误。
                raise ValueError(f"EPUB 正文文件缺失或云下载不完整：{href}")
            if "html" not in mtype and not href.lower().endswith((".xhtml", ".html", ".htm")):
                continue
            raw_html = zf.read(href).decode("utf-8", errors="ignore")
            from chapter_structure import split_epub_html
            entries = [(key.partition("#")[2], label) for key, label in toc_map.items()
                       if key.partition("#")[0] == href]
            sections = split_epub_html(raw_html, entries, f"第 {len(chapters) + 1} 节")
            chapters.extend(sections)

    return {
        "title": title,
        "author": author,
        "publisher": publisher,
        "language": language or "zh",
        "source_format": source_format,
        "chapters": chapters,
    }


def read_text_with_fallback(txt_path: Path) -> str:
    raw = txt_path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk", "big5", "utf-16"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def split_text_into_chapters(full_text: str, fallback_section_chars: int = 8000) -> list:
    """按中英文章回正则切分章节；若无明显章节标题，则按自然段切分为约 8000 字一节。"""
    lines = full_text.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    hits = []
    for idx, ln in enumerate(lines):
        s = ln.strip()
        if not s or len(s) > 65:
            continue
        if any(p.match(s) for p in CHAPTER_HEADING_PATTERNS):
            hits.append((idx, s))

    chapters = []
    if len(hits) >= 2:
        # 序言前若有实质内容，收进“卷首 / 导言”
        if hits[0][0] > 0:
            pre = normalize_markdown("\n".join(lines[: hits[0][0]]))
            if len(re.sub(r"\s+", "", pre)) >= 80:
                chapters.append(("卷首", pre))
        for i, (start_idx, heading) in enumerate(hits):
            end_idx = hits[i + 1][0] if i + 1 < len(hits) else len(lines)
            body = normalize_markdown("\n".join(lines[start_idx + 1 : end_idx]))
            if len(re.sub(r"\s+", "", body)) >= 20:
                chapters.append((heading, body))
        if chapters:
            return chapters

    # 兜底：无章回结构时按自然段切分
    cleaned = normalize_markdown(full_text)
    paras = [p.strip() for p in re.split(r"\n\s*\n", cleaned) if p.strip()]
    if not paras:
        return []
    buf, buf_len, sec_idx = [], 0, 1
    for p in paras:
        if buf and buf_len + len(p) > fallback_section_chars:
            chapters.append((f"第 {sec_idx:02d} 节", "\n\n".join(buf)))
            buf, buf_len = [p], len(p)
            sec_idx += 1
        else:
            buf.append(p)
            buf_len += len(p)
    if buf:
        chapters.append((f"第 {sec_idx:02d} 节", "\n\n".join(buf)))
    return chapters


def convert_txt(txt_path: Path) -> dict:
    title, author = parse_title_author_from_stem(txt_path.stem)
    text = read_text_with_fallback(txt_path)
    chapters = split_text_into_chapters(text)
    return {
        "title": title,
        "author": author,
        "publisher": "",
        "language": "zh",
        "source_format": "TXT",
        "chapters": chapters,
    }


def extract_pdf_pages_via_macos_pdfkit(pdf_path: Path) -> dict:
    """使用 macOS 原生 PDFKit（通过 JXA）提取 PDF 元数据与逐页纯文本，零第三方依赖。"""
    jxa_script = r"""
ObjC.import('Foundation');
ObjC.import('PDFKit');
function run(argv) {
    var path = argv[0];
    var url = $.NSURL.fileURLWithPath(path);
    var doc = $.PDFDocument.alloc.initWithURL(url);
    if (!doc || doc.isNil()) {
        return JSON.stringify({error: "无法打开 PDF 文件"});
    }
    var attrs = doc.documentAttributes;
    var title = "";
    var author = "";
    if (attrs && !attrs.isNil()) {
        var t = attrs.objectForKey("Title");
        var a = attrs.objectForKey("Author");
        if (t && !t.isNil()) title = ObjC.unwrap(t);
        if (a && !a.isNil()) author = ObjC.unwrap(a);
    }
    var count = doc.pageCount;
    var pages = [];
    for (var i = 0; i < count; i++) {
        var page = doc.pageAtIndex(i);
        var txt = "";
        if (page && !page.isNil()) {
            var s = page.string;
            if (s && !s.isNil()) txt = ObjC.unwrap(s);
        }
        pages.push(txt);
    }
    return JSON.stringify({title: title, author: author, page_count: count, pages: pages});
}
"""
    proc = subprocess.run(
        ["osascript", "-l", "JavaScript", "-e", jxa_script, str(pdf_path)],
        capture_output=True,
        text=True,
        timeout=180,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"macOS PDFKit 解析失败：{proc.stderr.strip()}")
    data = json.loads(proc.stdout.strip() or "{}")
    if "error" in data:
        raise RuntimeError(data["error"])
    return data


def extract_pdf_pages(pdf_path: Path) -> tuple:
    """按优先级提取 PDF 文本：PyMuPDF(fitz) -> pypdf -> pdftotext -> macOS PDFKit。"""
    try:
        import fitz  # type: ignore
        doc = fitz.open(str(pdf_path))
        meta = doc.metadata or {}
        pages = [page.get_text("text") or "" for page in doc]
        doc.close()
        return meta.get("title", ""), meta.get("author", ""), pages, "PyMuPDF"
    except ImportError:
        pass

    try:
        from pypdf import PdfReader  # type: ignore
        reader = PdfReader(str(pdf_path))
        meta = reader.metadata or {}
        pages = [(p.extract_text() or "") for p in reader.pages]
        return str(meta.get("/Title", "") or ""), str(meta.get("/Author", "") or ""), pages, "pypdf"
    except ImportError:
        pass

    if shutil.which("pdftotext"):
        proc = subprocess.run(["pdftotext", str(pdf_path), "-"], capture_output=True, text=True, timeout=120)
        if proc.returncode == 0:
            pages = proc.stdout.split("\x0c")
            return "", "", pages, "pdftotext"

    data = extract_pdf_pages_via_macos_pdfkit(pdf_path)
    return data.get("title", ""), data.get("author", ""), data.get("pages", []), "macOS PDFKit"


def clean_pdf_page_text(raw: str) -> str:
    """清洗孤立页码行与基础 OCR 杂讯（保留单页行结构供拆章器定位标题）。"""
    from pdf_reflow import clean_cjk_ocr_noise, PURE_PAGE_NUM_RE
    lines = []
    for ln in raw.replace("\r\n", "\n").replace("\r", "\n").splitlines():
        s = ln.strip()
        if not s:
            lines.append("")
            continue
        # 跳过纯数字/罗马数字页码行
        if PURE_PAGE_NUM_RE.match(s):
            continue
        lines.append(clean_cjk_ocr_noise(s))
    return "\n".join(lines).strip()


def convert_pdf(pdf_path: Path, ocr_engine: str = "auto") -> dict:
    from metadata_quality import pdf_text_issue
    from chapter_structure import split_pdf_pages
    from pdf_reflow import reflow_pdf_chapter, label_front_matter_and_body
    import ocr_backend

    fallback_title, fallback_author = parse_title_author_from_stem(pdf_path.stem)
    explicit_ocr = (ocr_engine or "auto").strip().lower() in ("mineru", "marker", "vision", "mistral")

    meta_title, meta_author, pages, engine = ("", "", [], "")
    cleaned_pages = []
    need_ocr = explicit_ocr
    issue = ""

    if not explicit_ocr:
        meta_title, meta_author, pages, engine = extract_pdf_pages(pdf_path)
        cleaned_pages = [clean_pdf_page_text(p) for p in pages]
        issue = pdf_text_issue(cleaned_pages) or ""
        joined = "\n\n".join(p for p in cleaned_pages if p)
        if issue or len(re.sub(r"\s+", "", joined)) < 30:
            need_ocr = True

    title = (meta_title or "").strip() or fallback_title
    author = (meta_author or "").strip() or fallback_author

    if need_ocr:
        chosen = ocr_backend.resolve_engine(ocr_engine)
        if not chosen:
            hint = issue or f"PDF（{pdf_path.name}）几乎没有可提取文字层，可能是纯图片扫描版"
            raise RuntimeError(
                f"{hint}；未检测到可用 OCR 引擎。"
                "建议安装 MinerU（pip install -U mineru）或 Marker（pip install marker-pdf），"
                "或配置 MISTRAL_API_KEY 并使用 --ocr mistral。"
            )
        ocr_res = ocr_backend.ocr_pdf(pdf_path, engine=chosen)
        if ocr_res["mode"] == "markdown":
            raw_chaps = ocr_backend.split_markdown_by_headings(ocr_res["content"], fallback_title=title)
            if len(raw_chaps) == 1 and len(raw_chaps[0][1]) > 12000:
                raw_chaps = split_text_into_chapters(raw_chaps[0][1])
            chapters = label_front_matter_and_body(raw_chaps)
            return {
                "title": title,
                "author": author,
                "publisher": "",
                "language": "zh",
                "source_format": ocr_res["source_format"],
                "chapters": chapters,
                "chapter_structure": {"method": f"ocr_{chosen}_markdown", "reflowed": True},
            }
        cleaned_pages = [clean_pdf_page_text(p) for p in ocr_res["content"]]
        engine = ocr_res["source_format"].replace("PDF (", "").rstrip(")")

    chapters, structure = split_pdf_pages(pdf_path, cleaned_pages)
    # 对每章执行 PDF/OCR 智能重排（去页眉、合并硬断行、提升章内小节）并标注前页/正文起止
    reflowed = []
    for chap_title, chap_body in chapters:
        body = reflow_pdf_chapter(chap_body, book_title=title, chapter_title=chap_title)
        if body:
            reflowed.append((chap_title, body))
    chapters = label_front_matter_and_body(reflowed)
    structure["reflowed"] = True
    return {
        "title": title,
        "author": author,
        "publisher": "",
        "language": "zh",
        "source_format": f"PDF ({engine} · 已重排)",
        "chapters": chapters,
        "chapter_structure": structure,
    }


def find_calibre_convert() -> str:
    env_path = os.environ.get("CALIBRE_CONVERT", "").strip()
    if env_path and os.path.exists(env_path):
        return env_path
    found = shutil.which("ebook-convert")
    if found:
        return found
    candidates = [
        "/Applications/calibre.app/Contents/MacOS/ebook-convert",
        "/Applications/Calibre.app/Contents/MacOS/ebook-convert",
        os.path.expanduser("~/Applications/calibre.app/Contents/MacOS/ebook-convert"),
        os.path.expanduser("~/Applications/Calibre.app/Contents/MacOS/ebook-convert"),
        "/opt/homebrew/bin/ebook-convert",
        "/usr/local/bin/ebook-convert",
    ]
    for p in candidates:
        if os.path.exists(p):
            return p
    return ""


def convert_kindle(book_path: Path) -> dict:
    """将 AZW3 / MOBI / KF8 转为临时 EPUB 后复用同一拆章管线。"""
    ext_label = book_path.suffix.lstrip(".").upper()
    converter = find_calibre_convert()
    if converter:
        with tempfile.TemporaryDirectory(prefix="loki_lib_") as tmpdir:
            tmp_epub = Path(tmpdir) / f"{book_path.stem}.epub"
            proc = subprocess.run(
                [converter, str(book_path), str(tmp_epub)],
                capture_output=True,
                text=True,
                timeout=300,
            )
            if proc.returncode != 0 or not tmp_epub.exists():
                raise RuntimeError(f"Calibre 转译失败：{proc.stderr.strip()[:240]}")
            return convert_epub(tmp_epub, source_format=ext_label)

    if book_path.suffix.lower() not in {".mobi", ".azw3", ".kf8"}:
        raise RuntimeError("此格式需要本机 Calibre ebook-convert；未找到转换器")

    # 备选：检查是否安装了 python mobi 包
    try:
        import mobi  # type: ignore
        with tempfile.TemporaryDirectory(prefix="loki_lib_") as tmpdir:
            extracted_dir, filepath = mobi.extract(str(book_path))
            fp = Path(filepath)
            if fp.suffix.lower() == ".epub":
                return convert_epub(fp, source_format=ext_label)
            if fp.suffix.lower() in (".html", ".htm"):
                parser = HTMLToMarkdownParser()
                parser.feed(fp.read_text(encoding="utf-8", errors="ignore"))
                md, _ = parser.get_markdown()
                title, author = parse_title_author_from_stem(book_path.stem)
                return {
                    "title": title,
                    "author": author,
                    "publisher": "",
                    "language": "zh",
                    "source_format": ext_label,
                    "chapters": split_text_into_chapters(md),
                }
    except ImportError:
        pass

    raise RuntimeError(
        f"暂未检测到 AZW3/MOBI 转译引擎（处理 {book_path.name} 需要 Calibre 或 python mobi 库）。\n"
        "  一键安装方式（任选其一）：\n"
        "    1) brew install --cask calibre   （推荐，完整支持 AZW3/MOBI/KF8）\n"
        "    2) pip3 install mobi             （轻量 Python 解包）"
    )


def write_book_manuscripts(book_data: dict, src_path: Path, category_hint: str = "") -> Path:
    from metadata_quality import recover_metadata, split_document_bundle
    fallback_title, fallback_author = parse_title_author_from_stem(src_path.stem)
    book_data['title'], book_data['author'] = recover_metadata(
        book_data.get('title'), book_data.get('author'), book_data['chapters'],
        fallback_title, fallback_author)
    book_data['chapters'] = split_document_bundle(book_data['chapters'])
    book_dir_name = safe_filename(book_data["title"], max_len=64)
    out_dir = MANUSCRIPT_DIR / book_dir_name
    if not book_data["chapters"]:
        raise RuntimeError(f"未能从 {src_path.name} 提取出有效正文章节")
    # 不同来源的同名书不能覆盖已经入库的章节。
    meta_path = out_dir / "book.json"
    if out_dir.exists():
        same_source = False
        if meta_path.exists():
            previous = json.loads(meta_path.read_text(encoding="utf-8"))
            same_source = Path(previous.get("source_file", "")).resolve() == src_path.resolve()
        if not same_source:
            source_key = hashlib.sha256(str(src_path.resolve()).encode()).hexdigest()[:12]
            out_dir = MANUSCRIPT_DIR / f"{book_dir_name}--{source_key}"
    out_dir.mkdir(parents=True, exist_ok=True)

    # 清理旧章节文件（保留非数字前缀的自定义文件）
    for old_md in out_dir.glob("*.md"):
        if re.match(r"^\d{3,4}-", old_md.name):
            old_md.unlink()

    chapters = book_data["chapters"]
    if not chapters:
        raise RuntimeError(f"未能从 {src_path.name} 提取出有效正文章节")

    for idx, (chap_title, chap_body) in enumerate(chapters, 1):
        fname = f"{idx:03d}-{safe_filename(chap_title, max_len=48)}.md"
        header = [
            f"# {chap_title}",
            "",
            f"- 书名：《{book_data['title']}》",
            f"- 作者：{book_data['author']}",
            f"- 来源格式：{book_data['source_format']}",
            f"- 章节序号：{idx}",
            "",
            chap_body.strip(),
            "",
        ]
        (out_dir / fname).write_text("\n".join(header), encoding="utf-8")

    st = src_path.stat()
    meta = {
        "title": book_data["title"],
        "author": book_data["author"],
        "publisher": book_data.get("publisher", ""),
        "language": book_data.get("language", "zh"),
        "source_format": book_data["source_format"],
        "source_file": str(src_path),
        "source_mtime": st.st_mtime,
        "source_size": st.st_size,
        "category_hint": category_hint,
        "chapter_count": len(chapters),
        "chapter_structure": book_data.get("chapter_structure", {}),
        "ingested_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    (out_dir / "book.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_dir


def find_existing_book_meta(src_path: Path):
    """检查该原书是否已转译且未发生修改。"""
    if not MANUSCRIPT_DIR.exists():
        return None
    st = src_path.stat()
    src_str = str(src_path.resolve())
    for meta_file in MANUSCRIPT_DIR.glob("*/book.json"):
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except Exception:
            continue
        if Path(meta.get("source_file", "")).resolve() == Path(src_str):
            if abs(meta.get("source_mtime", 0) - st.st_mtime) <= 1.0 and meta.get("source_size") == st.st_size:
                return meta_file.parent
    return None


def ingest_single_book(src_path: Path, force: bool = False, category_hint: str = "", ocr_engine: str = "auto") -> dict:
    src_path = src_path.resolve()
    if getattr(src_path.stat(), "st_flags", 0) & 0x40000000:
        raise RuntimeError("原书为云端占位文件，请先下载到本机后再入库")
    ext = src_path.suffix.lower()
    if ext not in SUPPORTED_EXTS:
        return {"status": "unsupported", "file": str(src_path)}

    if not force:
        existing_dir = find_existing_book_meta(src_path)
        if existing_dir:
            return {"status": "skipped", "file": src_path.name, "out_dir": str(existing_dir)}

    if ext == ".epub":
        data = convert_epub(src_path)
    elif ext == ".txt":
        data = convert_txt(src_path)
    elif ext == ".pdf":
        data = convert_pdf(src_path, ocr_engine=ocr_engine)
    elif ext in CALIBRE_EXTS:
        data = convert_kindle(src_path)
    else:
        return {"status": "unsupported", "file": str(src_path)}

    out_dir = write_book_manuscripts(data, src_path, category_hint=category_hint)
    return {
        "status": "converted",
        "file": src_path.name,
        "title": data["title"],
        "author": data["author"],
        "format": data["source_format"],
        "chapters": len(data["chapters"]),
        "out_dir": str(out_dir),
    }


def ingest_all(target_paths=None, force: bool = False, quiet: bool = False, ocr_engine: str = "auto") -> dict:
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    MANUSCRIPT_DIR.mkdir(parents=True, exist_ok=True)

    candidates = []
    if target_paths:
        for tp in target_paths:
            p = Path(tp).expanduser().resolve()
            if p.is_file():
                candidates.append((p, ""))
            elif p.is_dir():
                for child in sorted(p.rglob("*")):
                    if child.is_file() and child.suffix.lower() in SUPPORTED_EXTS and not child.name.startswith("."):
                        rel_parent = child.parent.relative_to(p)
                        hint = rel_parent.parts[0] if rel_parent.parts else ""
                        candidates.append((child, hint))
    else:
        for child in sorted(INBOX_DIR.rglob("*")):
            if child.is_file() and child.suffix.lower() in SUPPORTED_EXTS and not child.name.startswith("."):
                rel_parent = child.parent.relative_to(INBOX_DIR)
                hint = rel_parent.parts[0] if rel_parent.parts else ""
                candidates.append((child, hint))

    summary = {"converted": [], "skipped": [], "errors": []}
    if not candidates:
        if not quiet:
            print(f"未在 {INBOX_DIR} 发现待转译电子书（支持 EPUB / AZW3 / MOBI / TXT / PDF）。")
        return summary

    for src_path, hint in candidates:
        try:
            res = ingest_single_book(src_path, force=force, category_hint=hint, ocr_engine=ocr_engine)
            if res["status"] == "converted":
                summary["converted"].append(res)
                if not quiet:
                    print(
                        f"[已转译] 《{res['title']}》（{res['author']} · {res['format']}）"
                        f"→ {res['chapters']} 章｜输出：{Path(res['out_dir']).name}/"
                    )
            elif res["status"] == "skipped":
                summary["skipped"].append(res)
            else:
                summary["errors"].append({"file": str(src_path), "error": "尚不支持此格式转译"})
        except Exception as exc:
            summary["errors"].append({"file": src_path.name, "error": str(exc)})
            if not quiet:
                print(f"[跳过/失败] {src_path.name}：{exc}", file=sys.stderr)

    if not quiet:
        print(
            f"\n转译汇总：新转译 {len(summary['converted'])} 本，"
            f"已存在跳过 {len(summary['skipped'])} 本，失败 {len(summary['errors'])} 本。"
        )
    return summary


def main():
    parser = argparse.ArgumentParser(description="私人图书馆多格式电子书转译管线（EPUB/AZW3/TXT/PDF -> 章节 Markdown）")
    parser.add_argument("paths", nargs="*", help="可选：指定单本电子书或目录；留空则扫描 ../原书入库/")
    parser.add_argument("--force", action="store_true", help="强制重新转译已入库原书")
    parser.add_argument("--quiet", action="store_true", help="静默模式")
    parser.add_argument("--ocr", default="auto", choices=["auto", "none", "vision", "marker", "mineru", "mistral"])
    args = parser.parse_args()
    ingest_all(target_paths=args.paths or None, force=args.force, quiet=args.quiet, ocr_engine=args.ocr)


if __name__ == "__main__":
    main()
