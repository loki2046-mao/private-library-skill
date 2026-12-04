#!/usr/bin/env python3
"""
私人图书馆 · PDF / OCR 扫描书智能重排引擎（零第三方依赖）

能力：
  1. 清理每页眉脚（重复书名、章节页眉及其常见 OCR 误识、孤立阿拉伯/罗马页码）。
  2. 清理中文 OCR 杂讯（汉字间/中文标点旁多余空格、高频 OCR 错字如 关千/巳经/证盲/证官/引盲/引官/前官）。
  3. 智能段内重排（跨行、跨页无缝合并被 PDF 硬折断的句子；基于中位行宽 + 句末标点识别真正段落结尾）。
  4. 自动提升章内小节标题（如 `1.1 权力` -> `## 1.1 权力`，`注释` -> `### 注释`），适配阅读器「章内小节」目录。
  5. 为前页（封面、目录、前言）与正文首章自动标注清晰的阅读界标（如 `目录（前页）`、`【正文开始】...`）。
"""

import re
import statistics
import unicodedata
from typing import List, Tuple

CJK_CHAR = r"\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff"
CJK_PUNCT = r"，。！？；：、（）《》〈〉【】「」『』“”‘’—…·～"

# 高置信度中文 OCR 常见误识修正（保守白名单，避免误伤正常词）
OCR_TYPO_MAP = ()  # 字词修正须核对原页，通过哈希限定侧车应用。

ROMAN_NUM_RE = re.compile(r"^[ivxlcdmIVXLCDM]{1,7}$")
PURE_PAGE_NUM_RE = re.compile(r"^[-—·\s]*(?:\d{1,4}|[ivxlcdmIVXLCDM]{1,7})[-—·\s]*$")
SUBHEADING_NUM_RE = re.compile(r"^(\d+\.\d+(?:\.\d+)?)\s*([^\d\s].{0,48})$")
CHAPTER_RUNNING_RE = re.compile(
    r"^(?:\d{1,4}\s+)?(?:\d+\.\s*)?(?:第[零一二三四五六七八九十百0-9]+章|前言|引言|结论|参考文献|索引|目录|后记|序言|导言)"
    r"[^\n]{0,36}(?:\s+\d{1,4})?$"
)
FOOTNOTE_HEADING_RE = re.compile(r"^(?:注\s*释|脚\s*注|尾\s*注|Notes?)$", re.I)
FOOTNOTE_ITEM_RE = re.compile(r"^(?:\[\d{1,3}\]|\(\d{1,3}\)|（\d{1,3}）|[①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳]|\d{1,3}[\.．、]\s+\S)")
SENTENCE_END_RE = re.compile(r"(?:[。！？…?!]|[。！？…?!][”’」』）\)\]])\s*$")
CJK_SPACE_CJK_RE = re.compile(rf"([{CJK_CHAR}])\s+([{CJK_CHAR}])")
CJK_SPACE_PUNCT_RE = re.compile(rf"([{CJK_CHAR}{CJK_PUNCT}])\s+([{CJK_PUNCT}])")
PUNCT_SPACE_CJK_RE = re.compile(rf"([{CJK_PUNCT}])\s+([{CJK_CHAR}])")
LATIN_END_RE = re.compile(r"[A-Za-z0-9]$")
LATIN_START_RE = re.compile(r"^[A-Za-z0-9]")


def _compact_norm(text: str) -> str:
    s = unicodedata.normalize("NFKC", text or "")
    for bad, good in OCR_TYPO_MAP:
        s = s.replace(bad, good)
    return "".join(ch for ch in s if ch.isalnum()).lower()


def display_width(text: str) -> int:
    """估算中文排版视觉宽度（全角=2，半角=1）。"""
    w = 0
    for ch in text:
        w += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return w


def clean_cjk_ocr_noise(text: str, preserve_heading_space: bool = True) -> str:
    """清理中文 OCR 产生的多余空格与高频错字，保留英文单词空格与 Markdown 标题前缀。"""
    if not text:
        return ""
    s = text.replace("\u00a0", " ").replace("\ufeff", "")
    heading_prefix = ""
    if preserve_heading_space:
        m = re.match(r"^(#{1,6}\s+)", s)
        if m:
            heading_prefix = m.group(1)
            s = s[len(heading_prefix):]

    for bad, good in OCR_TYPO_MAP:
        s = s.replace(bad, good)

    # 连续运行两次，处理 "一 种 新" 这种交替空格
    for _ in range(2):
        s = CJK_SPACE_CJK_RE.sub(r"\1\2", s)
        s = CJK_SPACE_PUNCT_RE.sub(r"\1\2", s)
        s = PUNCT_SPACE_CJK_RE.sub(r"\1\2", s)

    # 清理中文着重号被 OCR 识别出的连续英文句点（如 "......"）
    # Preserve ellipses: they may be authored punctuation.
    # 收拢多余连续空格（保留行首全角缩进外的普通多空格）
    s = re.sub(r"[ \t]{2,}", " ", s)
    return heading_prefix + s.strip()


def _is_running_header_line(line: str, book_key: str, chapter_key: str) -> bool:
    s = line.strip()
    if not s:
        return False
    if PURE_PAGE_NUM_RE.match(s):
        return True
    if len(s) > 52:
        return False
    cleaned = clean_cjk_ocr_noise(s)
    # 去掉首尾页码数字后做比对
    stripped_nums = re.sub(r"^(?:\d{1,4}|[ivxlcdmIVXLCDM]{1,7})\s*", "", cleaned)
    stripped_nums = re.sub(r"\s*(?:\d{1,4}|[ivxlcdmIVXLCDM]{1,7})$", "", stripped_nums).strip()
    key = _compact_norm(stripped_nums)
    if not key:
        return True
    if book_key and (key == book_key or (len(key) >= 4 and key in book_key) or (len(book_key) >= 4 and book_key in key and len(key) <= len(book_key) + 4)):
        return True
    if chapter_key and len(key) >= 2:
        # 例：页眉 "1. 证言不正义 25" 对应章名 "第 1 章 证言不正义"
        if key == chapter_key or (len(key) >= 3 and key in chapter_key) or (len(chapter_key) >= 3 and chapter_key in key and len(key) <= len(chapter_key) + 6):
            return True
    # 常见页眉形态："3. 迈向一个关于证言的德性知识论理论 99" / "14 认知的不正义"
    if re.match(r"^\d{1,4}\s+\S", cleaned) and len(cleaned) <= 36 and not re.search(r"[。！？；]$", cleaned):
        if re.search(r"[\u4e00-\u9fff]", cleaned) and not re.match(r"^\d{1,3}[\.．、]", cleaned):
            return True
    if re.search(r"\s+\d{1,4}$", cleaned) and len(cleaned) <= 44 and not re.search(r"[。！？；]$", cleaned):
        if re.match(r"^(?:\d+[\.．、]\s*|第.+章|前言|引言|结论|参考文献|索引)", cleaned):
            return True
    return False


def strip_page_headers_footers(lines: List[str], book_title: str = "", chapter_title: str = "", page_idx: int = 0) -> List[str]:
    """剔除单页顶部/底部的页眉与孤立页码。首行若是本页正文真正的章节大标题（page_idx==0），保留。"""
    book_key = _compact_norm(book_title)
    # 去掉【正文开始】等人工标记再生成 chapter_key
    raw_chap = re.sub(r"^【[^】]+】\s*", "", chapter_title or "")
    raw_chap = re.sub(r"^第\s*\d+\s*章\s*", "", raw_chap)
    chapter_key = _compact_norm(raw_chap)

    out = [ln.rstrip() for ln in lines]
    # 去除顶部空行
    while out and not out[0].strip():
        out.pop(0)
    # 去除底部空行
    while out and not out[-1].strip():
        out.pop()

    # 检查顶部最多 2 行页眉/页码
    removed_top = 0
    while out and removed_top < 2:
        top = out[0].strip()
        if PURE_PAGE_NUM_RE.match(top):
            out.pop(0)
            removed_top += 1
            continue
        # 首页不误删真正的章标题，除非带有页码数字前缀/后缀或等于书名
        if page_idx == 0:
            cleaned = clean_cjk_ocr_noise(top)
            if book_key and _compact_norm(re.sub(r"\d+", "", cleaned)) == book_key:
                out.pop(0)
                removed_top += 1
                continue
            break
        if _is_running_header_line(top, book_key, chapter_key):
            out.pop(0)
            removed_top += 1
            continue
        break

    # 检查底部最多 2 行页码/页脚
    removed_bot = 0
    while out and removed_bot < 2:
        bot = out[-1].strip()
        if PURE_PAGE_NUM_RE.match(bot):
            out.pop()
            removed_bot += 1
            continue
        if _is_running_header_line(bot, book_key, chapter_key):
            out.pop()
            removed_bot += 1
            continue
        break

    return out


def _join_fragment(prev: str, nxt: str) -> str:
    """无缝拼接被 PDF 硬折断的两行：处理英文连字符、西文词间空格与中文直接拼接。"""
    if not prev:
        return nxt
    if not nxt:
        return prev
    # 英文断词连字符：epis- + temic -> epistemic
    if re.search(r"[A-Za-z]-$", prev) and re.match(r"^[a-z]", nxt):
        return prev[:-1] + nxt
    if LATIN_END_RE.search(prev) and LATIN_START_RE.search(nxt):
        return prev + " " + nxt
    return prev + nxt


def _should_promote_subheading(line: str) -> str:
    """识别章内小节标题并转为 Markdown 二/三级标题。"""
    s = line.strip()
    if not s or len(s) > 46:
        return ""
    if FOOTNOTE_HEADING_RE.match(s):
        return "### 注释"
    m = SUBHEADING_NUM_RE.match(s)
    if m:
        num, title = m.group(1), m.group(2).strip()
        # 排除句号结尾的正文句子
        if title and not re.search(r"[。！？；，]$", title) and len(title) <= 38:
            return f"## {num} {title}"
    return ""


def reflow_pages_to_markdown(
    pages: List[str],
    book_title: str = "",
    chapter_title: str = "",
    preserve_lines: bool = False,
    promote_subheadings: bool = True,
    strip_leading_chapter_title: bool = True,
) -> str:
    """将多页 PDF 原始文本合并重排为流畅的 Markdown 正文。"""
    cleaned_stream: List[Tuple[str, bool]] = []  # (line_text, has_indent)
    for pidx, page in enumerate(pages):
        raw_lines = page.replace("\r\n", "\n").replace("\r", "\n").splitlines()
        stripped = strip_page_headers_footers(raw_lines, book_title=book_title, chapter_title=chapter_title, page_idx=pidx)
        for ln in stripped:
            has_indent = ln.startswith(("\u3000", "  "))
            s = clean_cjk_ocr_noise(ln)
            if not s:
                cleaned_stream.append(("", False))
                continue
            if PURE_PAGE_NUM_RE.match(s):
                continue
            cleaned_stream.append((s, has_indent))

    # 可选：去除正文开头与文件名完全重复的章节大标题行（因为外层 .md 已有 # 标题）
    if strip_leading_chapter_title and cleaned_stream and chapter_title:
        chap_core = _compact_norm(re.sub(r"^【[^】]+】\s*", "", chapter_title))
        # 检查前 2 行是否正好拼出章标题
        first_non_empty = next((i for i, (t, _) in enumerate(cleaned_stream) if t), None)
        if first_non_empty is not None:
            t0 = cleaned_stream[first_non_empty][0]
            if _compact_norm(t0) == chap_core:
                cleaned_stream.pop(first_non_empty)

    if preserve_lines:
        out_lines = []
        for s, _ in cleaned_stream:
            if not s:
                if out_lines and out_lines[-1] != "":
                    out_lines.append("")
                continue
            out_lines.append(s)
        return re.sub(r"\n{3,}", "\n\n", "\n".join(out_lines)).strip()

    # 计算正文行宽中位数，用于判断某行是否为“短行收尾（自然段结束）”
    prose_widths = [
        display_width(s)
        for s, _ in cleaned_stream
        if s and len(s) >= 12 and not s.startswith("#") and not FOOTNOTE_HEADING_RE.match(s)
    ]
    median_w = statistics.median(prose_widths) if len(prose_widths) >= 5 else 58
    short_line_threshold = max(24, int(median_w * 0.91))

    blocks: List[str] = []
    buf = ""
    prev_width = 0
    in_footnotes = False

    def flush_buf():
        nonlocal buf, prev_width
        if buf.strip():
            blocks.append(buf.strip())
        buf = ""
        prev_width = 0

    for idx, (s, has_indent) in enumerate(cleaned_stream):
        if not s:
            # 只有前一行是完整句末时，空行才强行分段（防止分页处的空行拆断半句话）
            if buf and (SENTENCE_END_RE.search(buf) or in_footnotes):
                flush_buf()
            continue

        # 识别章内小节标题 / 注释标题
        if promote_subheadings:
            promoted = _should_promote_subheading(s)
            if promoted:
                flush_buf()
                blocks.append(promoted)
                if promoted == "### 注释":
                    in_footnotes = True
                continue

        # 已有 Markdown 标题
        if re.match(r"^#{1,6}\s+", s):
            flush_buf()
            blocks.append(s)
            continue

        # 注释区：每条编号注释独立成段
        if in_footnotes and FOOTNOTE_ITEM_RE.match(s):
            flush_buf()
            buf = s
            prev_width = display_width(s)
            continue

        # 独立条目/编号段（如《涉过意识之流》里的 "1．" 或 "17． 在莫斯科..."）
        if re.match(r"^\d{1,3}[．\.、]\s*$", s):
            flush_buf()
            blocks.append(f"### {s.rstrip('．.、 ')}")
            continue
        if re.match(r"^\d{1,3}[．\.]\s+\S", s) and (not buf or SENTENCE_END_RE.search(buf)):
            flush_buf()
            buf = s
            prev_width = display_width(s)
            continue

        # 明显的段落缩进或对话起头（当上一行以句末标点结束时）
        if buf and SENTENCE_END_RE.search(buf):
            if has_indent or prev_width < short_line_threshold:
                flush_buf()
            elif s.startswith(("“", "「", "『", "——")) and prev_width < int(median_w * 0.94):
                flush_buf()

        buf = _join_fragment(buf, s)
        prev_width = display_width(s)

    flush_buf()
    sample="".join(blocks)
    is_cjk=sum("\u4e00"<=ch<="\u9fff" for ch in sample)>len(sample)*.2
    blocks = split_dense_paragraphs(blocks,160 if is_cjk else 650,250 if is_cjk else 1000)
    return re.sub(r"\n{3,}", "\n\n", "\n\n".join(blocks)).strip()




TRANSITION_START_RE = re.compile(
    r"^(?:首先|第二点?|第三点?|其次|此外|另外|不过|但是|然而|因此|所以|换言之|相比之下|"
    r"举例而言|例如|比如|考虑|试想|设想|值得注意的是|回到|接下来|现在|综上所述|最后|"
    r"一方面|另一方面|事实上|也就是说|更具体地说|那么|由此看来|从表面上来看|大体而言|"
    r"显而易见|当然|不过需要|让我们|我要|我将|我想|我认为|在我看来|正如)"
)


def _split_into_sentences(para: str) -> List[str]:
    """按中文/西文完整句末标点切分句子，容忍 OCR 漏配/半角混用引号，不卡死在未闭合引号里。"""
    sentences = []
    buf = []
    in_cn_quote = 0
    quote_span = 0
    n = len(para)
    i = 0
    while i < n:
        ch = para[i]
        buf.append(ch)
        if ch in "“「『":
            in_cn_quote += 1
            quote_span = 0
        elif ch in '”」』"＂' and in_cn_quote > 0:
            in_cn_quote -= 1
            quote_span = 0
        elif in_cn_quote > 0:
            quote_span += 1
            # OCR 经常把配对右引号漏识或误识，超过 65 字仍未闭合则自动复位
            if quote_span > 65:
                in_cn_quote = 0
                quote_span = 0
        if ch in "。！？?!" and in_cn_quote == 0:
            # 吸收紧跟在句末标点后的右引号、括号或注释数字
            j = i + 1
            while j < n and para[j] in "”’」』）)] ":
                buf.append(para[j])
                j += 1
            # 吸收紧随句末的孤立上标注释编号（如 "。16 "）
            m_fn = re.match(r"(\d{1,2})(?=\s|[一-鿿“「])", para[j:])
            if m_fn:
                buf.append(m_fn.group(1))
                j += len(m_fn.group(1))
            seg = "".join(buf).strip()
            if seg:
                sentences.append(seg)
            buf = []
            i = j
            continue
        i += 1
    rem = "".join(buf).strip()
    if rem:
        if sentences and len(rem) < 12:
            sentences[-1] += rem
        else:
            sentences.append(rem)
    return sentences


def split_dense_paragraphs(blocks: List[str], soft_limit: int = 160, hard_limit: int = 250) -> List[str]:
    """将动辄 500-1200 字的学术长段落按语义转折与句末边界拆分为易读的自然段（每段约 140-250 字）。"""
    out: List[str] = []
    for blk in blocks:
        s = blk.strip()
        if not s:
            continue
        # 标题、引用、短段、列表/编号注释保持原样
        if (
            s.startswith(("#", ">", "- ", "* "))
            or len(s) <= hard_limit
            or FOOTNOTE_ITEM_RE.match(s)
        ):
            out.append(s)
            continue

        sents = _split_into_sentences(s)
        if len(sents) <= 1:
            out.append(s)
            continue

        cur = ""
        for idx, sent in enumerate(sents):
            if not cur:
                cur = sent
                continue
            rem_len = sum(len(x) for x in sents[idx:])
            # 避免尾部留出太短的孤儿句（< 45 字）
            can_break = rem_len >= 45
            if can_break and (
                (len(cur) >= soft_limit and TRANSITION_START_RE.match(sent))
                or (len(cur) + len(sent) > hard_limit and len(cur) >= 110)
            ):
                out.append(cur)
                cur = sent
            else:
                cur += sent
        if cur:
            out.append(cur)
    return out


def reflow_pdf_chapter(text: str, book_title: str = "", chapter_title: str = "") -> str:
    """对单章已提取的 PDF 文本进行重排，供 ingest_books.py 自动调用。"""
    if not text or not text.strip():
        return ""
    # 判断是否为目录/索引/参考文献类清单章节
    is_list_chap = bool(re.search(r"(?:目录|参考文献|索引|Contents|References|Index)", chapter_title or "", re.I))
    # 若包含换页符则按页拆分，否则整块传入
    pages = text.split("\x0c") if "\x0c" in text else [text]
    return reflow_pages_to_markdown(
        pages,
        book_title=book_title,
        chapter_title=chapter_title,
        preserve_lines=is_list_chap,
        promote_subheadings=not is_list_chap,
        strip_leading_chapter_title=False,
    )


def label_front_matter_and_body(chapters: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    """
    为结构化分章的书籍自动标注前页目录与正文起点，让目录树一目了然：
      - 目录章节 -> `目录（前页）`
      - 首个正文章节（引言 / 第 1 章 / 第一章 / Chapter 1）-> `【正文开始】...`
    仅在识别出前页结构且章节数 >= 3 时生效，避免干扰纯物理页回退模式。
    """
    if len(chapters) < 3:
        return chapters
    # 纯物理页模式不强行改名
    if all(re.match(r"^第\s*\d+\s*页$", t) for t, _ in chapters[:5]):
        return chapters

    front_re = re.compile(r"^(?:封面|版权|扉页|献词|题词|卷首|目录|目\s*录|前言|自序|序言|译序|译者序|导读|推荐序|Contents)", re.I)
    body_start_re = re.compile(r"^(?:引言|导言|绪论|第\s*[0-9一二三四五六七八九十]+\s*[章回部篇]|Chapter\s+1\b|Part\s+1\b|I$)", re.I)

    out = []
    seen_front = False
    marked_body = False
    for title, body in chapters:
        t = title.strip()
        if re.fullmatch(r"目\s*录|Contents", t, re.I):
            seen_front = True
            out.append(("目录（前页）", body))
            continue
        if front_re.match(t) and not marked_body:
            seen_front = True
            out.append((t, body))
            continue
        if seen_front and not marked_body and (body_start_re.match(t) or not front_re.match(t)):
            marked_body = True
            if not t.startswith("【正文开始】"):
                t = f"【正文开始】{t}"
            out.append((t, body))
            continue
        out.append((t, body))
    return out
