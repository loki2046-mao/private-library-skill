#!/usr/bin/env python3
"""
「私人图书馆」本地知识库增量同步与段落级索引构建脚本（Schema v2）：
- 沿用「看理想私人书房 v2」成熟内核：450–760 字段落级语义切片 + zlib 压缩 + Contentless FTS5
- 泛化作品表（works）与章节表（chapters），原生支持电子书来源格式、出版社与阅读状态
- 外部化元数据 metadata_overrides.json（分类、作者、阅读状态与人文同义词零代码维护）
- 自动扫描 ../笔记卡片/ 生成反向关联（Backlinks），并导出 catalog-data.js 与 书目分类总表.md
- 默认运行即增量同步；加 --full 强制全量重建。
"""

import argparse
import json
import os
import re
import sqlite3
import time
import zlib
from collections import defaultdict
from pathlib import Path

SYS_DIR = Path(__file__).resolve().parent
LIB_ROOT = SYS_DIR.parent
CORPUS_DIR = LIB_ROOT / "书稿库"
NOTES_DIR = LIB_ROOT / "笔记卡片"
DB_PATH = SYS_DIR / "私人图书馆.db"
OVERRIDES_PATH = SYS_DIR / "metadata_overrides.json"
CATALOG_JS_PATH = SYS_DIR / "catalog-data.js"
CATALOG_MD_PATH = LIB_ROOT / "书目分类总表.md"
SYNC_LOG_PATH = SYS_DIR / "更新日志.md"

SCHEMA_VERSION = "2"
CJK_RE = re.compile(r"([\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff])")


def load_overrides():
    if not OVERRIDES_PATH.exists():
        raise FileNotFoundError(f"缺少元数据配置文件：{OVERRIDES_PATH}")
    return json.loads(OVERRIDES_PATH.read_text(encoding="utf-8"))


def tokenize_for_fts(text: str) -> str:
    return CJK_RE.sub(r" \1 ", text) if text else ""


def compress_text(text: str) -> bytes:
    return zlib.compress(text.encode("utf-8"), level=6)


def decompress_text(blob: bytes) -> str:
    return zlib.decompress(blob).decode("utf-8")


def split_into_chunks(body: str, target_chars: int = 520, max_chars: int = 760):
    """按自然段聚合切分为 450–760 字语义块，保留字符偏移量。"""
    if not body:
        return []
    paras = re.split(r"\n\s*\n", body)
    chunks = []
    buf, buf_len, buf_start, cursor = [], 0, 0, 0

    for para in paras:
        p = para.strip()
        if not p:
            cursor += len(para) + 2
            continue
        p_len = len(p)
        if p_len > max_chars:
            if buf:
                chunks.append((buf_start, "\n\n".join(buf)))
                buf, buf_len = [], 0
            sents = re.split(r"(?<=[。！？!?.])", p)
            s_buf, s_len, s_start, s_cur = [], 0, cursor, cursor
            for s in sents:
                if not s:
                    continue
                if s_len + len(s) > max_chars and s_buf:
                    chunks.append((s_start, "".join(s_buf).strip()))
                    s_buf, s_len, s_start = [], 0, s_cur
                s_buf.append(s)
                s_len += len(s)
                s_cur += len(s)
            if s_buf:
                chunks.append((s_start, "".join(s_buf).strip()))
        else:
            if not buf:
                buf_start = cursor
            if buf_len + p_len > target_chars and buf:
                chunks.append((buf_start, "\n\n".join(buf)))
                buf, buf_len, buf_start = [p], p_len, cursor
            else:
                buf.append(p)
                buf_len += p_len
        cursor += len(para) + 2

    if buf:
        chunks.append((buf_start, "\n\n".join(buf)))
    return chunks


def classify_work(dir_name: str, full_name: str, overrides: dict, category_hint: str = "") -> str:
    exact_map = overrides.get("exact_category_map", {})
    categories = overrides.get("categories", [])
    if dir_name in exact_map:
        return exact_map[dir_name]
    if full_name in exact_map:
        return exact_map[full_name]
    if category_hint and category_hint in categories:
        return category_hint

    # 已核对书目使用 exact_category_map；新书仅接受明确体裁/主题短语。
    # 去掉宣传语，避免推荐书名、作者名或“战/爱/史”等单字误导分类。
    text = re.split(r"[（(【]", full_name, maxsplit=1)[0].casefold()
    matched = {
        rule["category"]
        for rule in overrides.get("category_keyword_rules", [])
        if rule.get("category") in categories
        and any(k.casefold() in text for k in rule.get("keywords", []))
    }
    if len(matched) == 1:
        return matched.pop()
    return "待核实 · 文本或书目信息异常"


def load_book_json(book_dir: Path) -> dict:
    meta_path = book_dir / "book.json"
    if meta_path.exists():
        try:
            return json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def parse_chapter(filepath: Path, work_dir: str, book_meta: dict):
    raw = filepath.read_text(encoding="utf-8", errors="ignore")
    lines = raw.splitlines()
    title = filepath.stem
    work_title = book_meta.get("title") or work_dir
    author = book_meta.get("author") or "待补"
    source_format = book_meta.get("source_format") or "MD"
    chap_num = 0
    body_start = 0

    for idx, line in enumerate(lines[:15]):
        s = line.strip()
        if s.startswith("# ") and title == filepath.stem:
            title = s[2:].strip()
            body_start = max(body_start, idx + 1)
        elif s.startswith("- 书名："):
            value = s[len("- 书名：") :].strip()
            if value.startswith('《') and value.endswith('》'):
                value = value[1:-1]
            work_title = value or work_title
            body_start = max(body_start, idx + 1)
        elif s.startswith("- 作者："):
            author = s[len("- 作者：") :].strip() or author
            body_start = max(body_start, idx + 1)
        elif s.startswith("- 来源格式："):
            source_format = s[len("- 来源格式：") :].strip() or source_format
            body_start = max(body_start, idx + 1)
        elif s.startswith("- 章节序号："):
            val = s[len("- 章节序号：") :].strip()
            if val.isdigit():
                chap_num = int(val)
            body_start = max(body_start, idx + 1)

    if chap_num == 0:
        m = re.match(r"^(\d{1,4})[-_ ]", filepath.name)
        if m:
            chap_num = int(m.group(1))

    body = "\n".join(lines[body_start:]).strip()
    clean_lines = [
        re.sub(r"[#*_`>\[\]]+", "", ln).strip()
        for ln in body.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    excerpt_src = " ".join(clean_lines)
    excerpt = excerpt_src[:140].strip() + ("…" if len(excerpt_src) > 140 else "")
    char_count = len(re.sub(r"\s+", "", body))
    st = filepath.stat()
    return {
        "chapter_num": chap_num,
        "title": title,
        "work_title": work_title,
        "author": author,
        "source_format": source_format,
        "body": body,
        "excerpt": excerpt,
        "char_count": char_count,
        "file_mtime": st.st_mtime,
        "file_size": st.st_size,
    }


def init_schema(conn):
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS meta (
            k TEXT PRIMARY KEY,
            v TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS works (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            dir_name TEXT UNIQUE NOT NULL,
            title TEXT NOT NULL,
            author TEXT NOT NULL DEFAULT '待补',
            publisher TEXT NOT NULL DEFAULT '',
            source_type TEXT NOT NULL DEFAULT 'book',
            source_format TEXT NOT NULL DEFAULT 'MD',
            category TEXT NOT NULL,
            read_status TEXT NOT NULL DEFAULT '未读',
            chapter_count INTEGER NOT NULL DEFAULT 0,
            total_chars INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS chapters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            work_id INTEGER NOT NULL,
            work_dir TEXT NOT NULL,
            work_title TEXT NOT NULL,
            author TEXT NOT NULL DEFAULT '待补',
            category TEXT NOT NULL,
            source_format TEXT NOT NULL DEFAULT 'MD',
            chapter_num INTEGER NOT NULL DEFAULT 0,
            title TEXT NOT NULL,
            rel_path TEXT UNIQUE NOT NULL,
            char_count INTEGER NOT NULL DEFAULT 0,
            excerpt TEXT,
            file_mtime REAL NOT NULL DEFAULT 0,
            file_size INTEGER NOT NULL DEFAULT 0,
            added_at TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (work_id) REFERENCES works(id)
        );

        CREATE TABLE IF NOT EXISTS chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chapter_id INTEGER NOT NULL,
            work_id INTEGER NOT NULL,
            chunk_idx INTEGER NOT NULL,
            char_start INTEGER NOT NULL DEFAULT 0,
            text_z BLOB NOT NULL,
            FOREIGN KEY (chapter_id) REFERENCES chapters(id)
        );

        CREATE INDEX IF NOT EXISTS idx_chapters_work ON chapters(work_id);
        CREATE INDEX IF NOT EXISTS idx_chapters_category ON chapters(category);
        CREATE INDEX IF NOT EXISTS idx_chapters_author ON chapters(author);
        CREATE INDEX IF NOT EXISTS idx_chapters_rel ON chapters(rel_path);
        CREATE INDEX IF NOT EXISTS idx_chunks_chapter ON chunks(chapter_id);
        CREATE INDEX IF NOT EXISTS idx_chunks_work ON chunks(work_id);

        CREATE VIRTUAL TABLE IF NOT EXISTS chapters_fts USING fts5(
            title_tok,
            work_tok,
            author_tok,
            content='',
            tokenize='unicode61'
        );

        CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
            text_tok,
            content='',
            tokenize='unicode61'
        );
        """
    )


def has_latest_schema(conn) -> bool:
    try:
        row = conn.execute("SELECT v FROM meta WHERE k='schema_version'").fetchone()
        return row is not None and row[0] == SCHEMA_VERSION
    except sqlite3.Error:
        return False


def fts_delete_chapter(cur, chap_id: int):
    row = cur.execute(
        "SELECT title, work_title, author FROM chapters WHERE id=?", (chap_id,)
    ).fetchone()
    if row:
        cur.execute(
            "INSERT INTO chapters_fts(chapters_fts, rowid, title_tok, work_tok, author_tok) VALUES('delete', ?, ?, ?, ?)",
            (chap_id, tokenize_for_fts(row[0]), tokenize_for_fts(row[1]), tokenize_for_fts(row[2])),
        )
    chunk_rows = cur.execute("SELECT id, text_z FROM chunks WHERE chapter_id=?", (chap_id,)).fetchall()
    for cid, text_z in chunk_rows:
        cur.execute(
            "INSERT INTO chunks_fts(chunks_fts, rowid, text_tok) VALUES('delete', ?, ?)",
            (cid, tokenize_for_fts(decompress_text(text_z))),
        )
    cur.execute("DELETE FROM chunks WHERE chapter_id=?", (chap_id,))


def insert_chapter_chunks(cur, chap_id: int, work_id: int, body: str):
    for idx, (char_start, text) in enumerate(split_into_chunks(body)):
        cur.execute(
            "INSERT INTO chunks (chapter_id, work_id, chunk_idx, char_start, text_z) VALUES (?, ?, ?, ?, ?)",
            (chap_id, work_id, idx, char_start, compress_text(text)),
        )
        cid = cur.lastrowid
        cur.execute(
            "INSERT INTO chunks_fts (rowid, text_tok) VALUES (?, ?)",
            (cid, tokenize_for_fts(text)),
        )


def scan_disk_files():
    disk = {}
    if not CORPUS_DIR.exists():
        return disk
    for work_dir in sorted(os.listdir(CORPUS_DIR)):
        wdir = CORPUS_DIR / work_dir
        if not wdir.is_dir() or work_dir.startswith("."):
            continue
        for fname in sorted(os.listdir(wdir)):
            if not fname.endswith(".md") or fname.startswith("."):
                continue
            fpath = wdir / fname
            st = fpath.stat()
            rel = f"{work_dir}/{fname}"
            disk[rel] = (work_dir, fpath, st.st_mtime, st.st_size)
    return disk


def scan_note_backlinks(works_catalog, chapters_light):
    notes_index = []
    if not NOTES_DIR.exists():
        return notes_index
    work_lookup = [(w["id"], [w["dir_name"], w["title"]]) for w in works_catalog]
    chap_id_set = {c[0] for c in chapters_light}

    for fpath in sorted(NOTES_DIR.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True):
        if fpath.name.startswith("."):
            continue
        text = fpath.read_text(encoding="utf-8", errors="ignore")
        title = fpath.stem
        for ln in text.splitlines()[:25]:
            if ln.startswith("# "):
                title = ln[2:].strip()
                break
        matched_works = [
            wid for wid, names in work_lookup
            if any(len(n) >= 2 and (f"《{n}》" in text or n in text) for n in names)
        ]
        matched_chaps = [
            int(m) for m in re.findall(r"\[ID:(\d+)\]|chapter_id[：:\s]+(\d+)", text)
            for m in m if m and int(m) in chap_id_set
        ]
        matched_rel = re.findall(r"书稿库/([^\s`\"'\n]+\.md)", text)
        notes_index.append({
            "file": fpath.name,
            "title": title,
            "mtime": int(fpath.stat().st_mtime),
            "work_ids": sorted(set(matched_works)),
            "chapter_ids": sorted(set(matched_chaps)),
            "rel_paths": sorted(set(matched_rel)),
        })
    return notes_index


def export_catalogs(conn, overrides: dict):
    works_rows = conn.execute(
        "SELECT id, dir_name, title, author, publisher, source_type, source_format, category, read_status, chapter_count, total_chars "
        "FROM works ORDER BY dir_name"
    ).fetchall()
    works_catalog = [
        {
            "id": r[0], "dir_name": r[1], "title": r[2], "author": r[3] or "待补",
            "publisher": r[4], "source_type": r[5], "source_format": r[6],
            "category": r[7], "read_status": r[8], "chapter_count": r[9], "total_chars": r[10],
        }
        for r in works_rows
    ]
    cat_works = defaultdict(list)
    author_works = defaultdict(list)
    for w in works_catalog:
        cat_works[w["category"]].append(w)
        author_works[w["author"]].append(w)

    authors_list = sorted(
        [
            {
                "name": name,
                "book_count": len(wlist),
                "chapter_count": sum(x["chapter_count"] for x in wlist),
                "total_chars": sum(x["total_chars"] for x in wlist),
            }
            for name, wlist in author_works.items()
        ],
        key=lambda x: (-x["book_count"], -x["chapter_count"], x["name"]),
    )

    chap_rows = conn.execute(
        "SELECT id, work_id, chapter_num, title, char_count, excerpt, rel_path, file_mtime "
        "FROM chapters ORDER BY work_id, chapter_num, id"
    ).fetchall()
    chapters_light = [[r[0], r[1], r[2], r[3], r[4], r[5], r[6], int(r[7] or 0)] for r in chap_rows]
    chunk_count = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    notes_index = scan_note_backlinks(works_catalog, chapters_light)

    total_chapters = len(chapters_light)
    total_chars_all = sum(w["total_chars"] for w in works_catalog)
    gen_at = time.strftime("%Y-%m-%d %H:%M:%S")
    categories = overrides.get("categories", [])
    use_cases = overrides.get("category_use_cases", {})

    payload = {
        "generated_at": gen_at,
        "stats": {
            "total_works": len(works_catalog),
            "total_authors": len(authors_list),
            "total_chapters": total_chapters,
            "total_chunks": chunk_count,
            "total_chars": total_chars_all,
            "total_notes": len(notes_index),
        },
        "authors": authors_list,
        "categories": [
            {
                "name": c,
                "use_case": use_cases.get(c, ""),
                "work_count": len(cat_works[c]),
                "chapter_count": sum(w["chapter_count"] for w in cat_works[c]),
                "total_chars": sum(w["total_chars"] for w in cat_works[c]),
            }
            for c in categories
        ],
        "works": works_catalog,
        "chapters": chapters_light,
        "notes_index": notes_index,
    }

    CATALOG_JS_PATH.write_text(
        "window.LIBRARY_CATALOG = "
        + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        + ";\n",
        encoding="utf-8",
    )

    md_lines = [
        "# 私人图书馆 · 书目与学科分类总表",
        "",
        f"> 最后同步：{gen_at} ｜ 仅限个人学习、精读与原创思考沉淀，严守版权底线。",
        f"> 总计：**{len(works_catalog)} 本书** / **{len(authors_list)} 位作者** / **{total_chapters:,} 章节** / **{chunk_count:,} 个语义切片** / 约 **{total_chars_all / 10000:,.1f} 万字**。",
        "",
        "## 一、按学科分类一览",
        "",
        "| 学科分类 | 书目数 | 章节数 | 总字数（万字） | 适合反哺的场景 |",
        "| :--- | ---: | ---: | ---: | :--- |",
    ]
    for c in categories:
        w_list = cat_works[c]
        c_cnt = sum(w["chapter_count"] for w in w_list)
        c_wan = sum(w["total_chars"] for w in w_list) / 10000
        md_lines.append(f"| {c} | {len(w_list)} | {c_cnt:,} | {c_wan:,.1f} | {use_cases.get(c, '')} |")

    md_lines.append("")
    for c in categories:
        w_list = sorted(cat_works[c], key=lambda x: (-x["total_chars"], x["title"]))
        if not w_list:
            continue
        md_lines.append(f"### {c}（{len(w_list)} 本）")
        md_lines.append("")
        for w in w_list:
            md_lines.append(
                f"- **《{w['title']}》**（{w['author']} · {w['source_format']} · {w['read_status']} · {w['chapter_count']} 章 · 约 {w['total_chars'] / 10000:.1f} 万字）"
            )
        md_lines.append("")
    CATALOG_MD_PATH.write_text("\n".join(md_lines), encoding="utf-8")
    return len(works_catalog), len(authors_list), total_chapters, chunk_count, total_chars_all


def append_sync_log(added_list, updated_count, removed_count, total_works, total_chapters):
    now = time.strftime("%Y-%m-%d %H:%M")
    if not SYNC_LOG_PATH.exists():
        SYNC_LOG_PATH.write_text("# 私人图书馆 · 增量更新日志\n\n", encoding="utf-8")
    lines = [
        f"## {now}（新增 {len(added_list)} 章 · 更新 {updated_count} 章 · 移除 {removed_count} 章｜累计 {total_works} 本 / {total_chapters:,} 章）",
        "",
    ]
    if added_list:
        by_work = defaultdict(list)
        for work_title, title in added_list:
            by_work[work_title].append(title)
        for wk, titles in sorted(by_work.items()):
            sample = "、".join(titles[:4]) + (f" 等 {len(titles)} 章" if len(titles) > 4 else "")
            lines.append(f"- **《{wk}》** (+{len(titles)})：{sample}")
        lines.append("")
    with SYNC_LOG_PATH.open("a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def sync_index(full_rebuild=False, quiet=False):
    t0 = time.time()
    SYS_DIR.mkdir(parents=True, exist_ok=True)
    CORPUS_DIR.mkdir(parents=True, exist_ok=True)
    NOTES_DIR.mkdir(parents=True, exist_ok=True)
    overrides = load_overrides()

    need_full = full_rebuild or not DB_PATH.exists()
    if not need_full:
        test_conn = sqlite3.connect(str(DB_PATH))
        if not has_latest_schema(test_conn):
            need_full = True
        test_conn.close()

    if need_full and DB_PATH.exists():
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(DB_PATH) + suffix)
            if p.exists():
                p.unlink()

    conn = sqlite3.connect(str(DB_PATH))
    cur = conn.cursor()
    cur.execute("PRAGMA journal_mode = WAL;")
    cur.execute("PRAGMA synchronous = NORMAL;")
    init_schema(conn)
    cur.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('schema_version', ?)", (SCHEMA_VERSION,))

    overrides_mtime = str(int(OVERRIDES_PATH.stat().st_mtime))
    prev_ov_row = cur.execute("SELECT v FROM meta WHERE k='overrides_mtime'").fetchone()
    overrides_changed = (prev_ov_row is None) or (prev_ov_row[0] != overrides_mtime)

    disk_files = scan_disk_files()
    existing = {}
    if not need_full:
        for r in cur.execute("SELECT id, rel_path, file_mtime, file_size FROM chapters").fetchall():
            existing[r[1]] = (r[0], r[2], r[3])

    to_add, to_update = [], []
    for rel, (work_dir, fpath, mtime, size) in disk_files.items():
        if rel not in existing:
            to_add.append((rel, work_dir, fpath))
        else:
            cid, old_mtime, old_size = existing[rel]
            if abs(mtime - old_mtime) > 1.0 or size != old_size:
                to_update.append((cid, rel, work_dir, fpath))

    to_remove = [existing[rel][0] for rel in existing if rel not in disk_files]

    if not need_full and not to_add and not to_update and not to_remove and not overrides_changed:
        conn.close()
        if not quiet:
            print(f"索引已是最新，无新增或变更章节（检查耗时 {(time.time()-t0)*1000:.0f} ms）。")
        return {"added": 0, "updated": 0, "removed": 0}

    book_meta_cache = {}
    def get_book_meta(wdir_name):
        if wdir_name not in book_meta_cache:
            book_meta_cache[wdir_name] = load_book_json(CORPUS_DIR / wdir_name)
        return book_meta_cache[wdir_name]

    work_map = {r[1]: r[0] for r in cur.execute("SELECT id, dir_name FROM works").fetchall()}
    exact_author = overrides.get("exact_author_map", {})
    exact_title = overrides.get("exact_title_map", {})
    status_map = overrides.get("read_status_map", {})

    def ensure_work(work_dir, work_title, author, source_format):
        bmeta = get_book_meta(work_dir)
        final_author = exact_author.get(work_dir) or exact_author.get(work_title) or author or "待补"
        cat = classify_work(work_dir, work_title, overrides, bmeta.get("category_hint", ""))
        rstatus = status_map.get(work_dir) or status_map.get(work_title) or "未读"
        pub = bmeta.get("publisher", "")
        if work_dir in work_map:
            return work_map[work_dir], final_author, cat
        cur.execute(
            """
            INSERT INTO works (dir_name, title, author, publisher, source_type, source_format, category, read_status, chapter_count, total_chars)
            VALUES (?, ?, ?, ?, 'book', ?, ?, ?, 0, 0)
            """,
            (work_dir, work_title, final_author, pub, source_format, cat, rstatus),
        )
        wid = cur.lastrowid
        work_map[work_dir] = wid
        return wid, final_author, cat

    def chapter_info(fpath, work_dir):
        info = parse_chapter(fpath, work_dir, get_book_meta(work_dir))
        info['work_title'] = exact_title.get(work_dir) or info['work_title']
        return info

    now_str = time.strftime("%Y-%m-%d %H:%M:%S")
    added_records = []

    for rel, work_dir, fpath in to_add:
        info = chapter_info(fpath, work_dir)
        wid, author, cat = ensure_work(work_dir, info["work_title"], info["author"], info["source_format"])
        cur.execute(
            """
            INSERT INTO chapters
            (work_id, work_dir, work_title, author, category, source_format, chapter_num, title, rel_path, char_count, excerpt, file_mtime, file_size, added_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                wid, work_dir, info["work_title"], author, cat, info["source_format"],
                info["chapter_num"], info["title"], rel, info["char_count"],
                info["excerpt"], info["file_mtime"], info["file_size"], now_str,
            ),
        )
        cid = cur.lastrowid
        cur.execute(
            "INSERT INTO chapters_fts (rowid, title_tok, work_tok, author_tok) VALUES (?, ?, ?, ?)",
            (cid, tokenize_for_fts(info["title"]), tokenize_for_fts(info["work_title"]), tokenize_for_fts(author)),
        )
        insert_chapter_chunks(cur, cid, wid, info["body"])
        added_records.append((info["work_title"], info["title"]))

    for chap_id, rel, work_dir, fpath in to_update:
        info = chapter_info(fpath, work_dir)
        wid, author, cat = ensure_work(work_dir, info["work_title"], info["author"], info["source_format"])
        fts_delete_chapter(cur, chap_id)
        cur.execute(
            """
            UPDATE chapters
            SET work_title=?, author=?, category=?, source_format=?, chapter_num=?, title=?, char_count=?, excerpt=?, file_mtime=?, file_size=?
            WHERE id=?
            """,
            (
                info["work_title"], author, cat, info["source_format"], info["chapter_num"],
                info["title"], info["char_count"], info["excerpt"], info["file_mtime"], info["file_size"], chap_id,
            ),
        )
        cur.execute(
            "INSERT INTO chapters_fts (rowid, title_tok, work_tok, author_tok) VALUES (?, ?, ?, ?)",
            (chap_id, tokenize_for_fts(info["title"]), tokenize_for_fts(info["work_title"]), tokenize_for_fts(author)),
        )
        insert_chapter_chunks(cur, chap_id, wid, info["body"])

    for chap_id in to_remove:
        fts_delete_chapter(cur, chap_id)
        cur.execute("DELETE FROM chapters WHERE id=?", (chap_id,))

    # 若 overrides 变更，刷新 works 与 chapters 的作者/分类/状态
    if overrides_changed:
        for wid, dname, wtitle, old_author in cur.execute("SELECT id, dir_name, title, author FROM works").fetchall():
            bmeta = get_book_meta(dname)
            new_title = exact_title.get(dname) or bmeta.get('title') or wtitle
            new_author = exact_author.get(dname) or exact_author.get(wtitle) or bmeta.get("author") or old_author or "待补"
            new_cat = classify_work(dname, wtitle, overrides, bmeta.get("category_hint", ""))
            new_status = status_map.get(dname) or status_map.get(wtitle) or "未读"
            cur.execute(
                "UPDATE works SET title=?, author=?, category=?, read_status=?, source_format=COALESCE(?,source_format) WHERE id=?",
                (new_title, new_author, new_cat, new_status, bmeta.get('source_format'), wid),
            )
            if new_author != old_author or new_title != wtitle:
                for cid, t, wt, prev_a in cur.execute(
                    "SELECT id, title, work_title, author FROM chapters WHERE work_id=?", (wid,)
                ).fetchall():
                    cur.execute(
                        "INSERT INTO chapters_fts(chapters_fts, rowid, title_tok, work_tok, author_tok) VALUES('delete', ?, ?, ?, ?)",
                        (cid, tokenize_for_fts(t), tokenize_for_fts(wt), tokenize_for_fts(prev_a)),
                    )
                    cur.execute(
                        "INSERT INTO chapters_fts(rowid, title_tok, work_tok, author_tok) VALUES(?, ?, ?, ?)",
                        (cid, tokenize_for_fts(t), tokenize_for_fts(new_title), tokenize_for_fts(new_author)),
                    )
            cur.execute("UPDATE chapters SET work_title=?, author=?, category=? WHERE work_id=?", (new_title, new_author, new_cat, wid))

    cur.execute(
        """
        UPDATE works SET
            chapter_count = (SELECT COUNT(*) FROM chapters WHERE chapters.work_id = works.id),
            total_chars = COALESCE((SELECT SUM(char_count) FROM chapters WHERE chapters.work_id = works.id), 0)
        """
    )
    cur.execute("DELETE FROM works WHERE chapter_count = 0")
    cur.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('overrides_mtime', ?)", (overrides_mtime,))
    conn.commit()

    if need_full:
        cur.execute("INSERT INTO chapters_fts(chapters_fts) VALUES('optimize');")
        cur.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('optimize');")
        conn.commit()
        cur.execute("PRAGMA wal_checkpoint(TRUNCATE);")

    total_works, total_authors, total_chapters, chunk_count, total_chars = export_catalogs(conn, overrides)
    conn.close()

    if not need_full and (added_records or to_update or to_remove):
        append_sync_log(added_records, len(to_update), len(to_remove), total_works, total_chapters)

    elapsed = time.time() - t0
    db_mb = DB_PATH.stat().st_size / (1024 * 1024) if DB_PATH.exists() else 0.0
    if not quiet:
        mode_lbl = "全量重建" if need_full else "增量同步"
        print(f"[{mode_lbl}] 完成 ({elapsed:.2f}s)｜新增 {len(added_records)} 章，更新 {len(to_update)} 章，移除 {len(to_remove)} 章")
        print(f"累计：{total_works} 本书 / {total_authors} 位作者 / {total_chapters:,} 章节 / {chunk_count:,} 个段落切片 / 约 {total_chars/10000:.1f} 万字")
        print(f"数据库体积：{db_mb:.2f} MB（段落级 Contentless FTS5 + zlib 压缩）")
    return {"added": len(added_records), "updated": len(to_update), "removed": len(to_remove)}


def main():
    parser = argparse.ArgumentParser(description="私人图书馆增量同步与段落级索引构建")
    parser.add_argument("--full", action="store_true", help="强制全量重建索引")
    parser.add_argument("--quiet", action="store_true", help="静默模式")
    args = parser.parse_args()
    sync_index(full_rebuild=args.full, quiet=args.quiet)


if __name__ == "__main__":
    main()
