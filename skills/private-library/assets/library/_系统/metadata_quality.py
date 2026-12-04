"""Conservative metadata cleanup; never infer authors from arbitrary body prose."""
import html
import re
import unicodedata

PLACEHOLDERS = {'', 'unknown', '未知作者', '待补', 'administrator', 'ssreader', 'aspose'}

def clean_metadata(value):
    return re.sub(r'\s+', ' ', re.sub(r'[\x00-\x1f\x7f]', ' ', html.unescape(value or ''))).strip()

def is_placeholder(value):
    return clean_metadata(value).lower() in PLACEHOLDERS

def recover_metadata(title, author, chapters, fallback_title='', fallback_author=''):
    """Only explicit publisher-style labels near front matter can override source tags."""
    title, author = clean_metadata(title), clean_metadata(author)
    text = '\n'.join(body[:5000] for _, body in chapters[:4])[:16000]
    labels = {}
    for line in text.splitlines():
        match = re.fullmatch(r'\s*(书\s*名|作\s*者|著\s*者)\s*[:：]\s*(.{1,160})\s*', line)
        if match:
            key = re.sub(r'\s', '', match[1])
            labels.setdefault(key, clean_metadata(match[2]))
    if is_placeholder(title) or title == '未知标题':
        title = labels.get('书名') or clean_metadata(fallback_title) or '书名未识别'
    if is_placeholder(author):
        author = labels.get('作者') or labels.get('著者') or (clean_metadata(fallback_author) if not is_placeholder(fallback_author) else '作者未识别')
    return title, author

def split_document_bundle(chapters):
    """Respect explicit source-file boundaries in merged technical documentation."""
    if len(chapters) != 1:
        return chapters
    _, body = chapters[0]
    marks = list(re.finditer(r'(?m)^File:\s+((?:skills[\\/])[^\n]+\.(?:md|txt))\s*$', body))
    if len(marks) < 3:
        return chapters
    result = []
    if body[:marks[0].start()].strip():
        result.append(('文档说明', body[:marks[0].start()].strip()))
    for i, mark in enumerate(marks):
        end = marks[i+1].start() if i+1 < len(marks) else len(body)
        result.append((mark[1].replace('\\', '/'), body[mark.start():end].strip()))
    assert re.sub(r'\s', '', ''.join(s for _, s in result)) == re.sub(r'\s', '', body)
    return result

def pdf_text_issue(pages):
    text=''.join(pages)
    chars=[c for c in text if not c.isspace()]
    if len(pages)>=20 and len(chars)/len(pages)<40:
        return '文字层质量不足：多页文件仅提取出极少文字'
    if chars and sum(unicodedata.category(c)=='Cn' or (unicodedata.category(c)=='Cc' and not c.isspace()) for c in chars)/len(chars)>.02:
        return '文字层乱码：大量未定义字符或控制符'
    return ''
