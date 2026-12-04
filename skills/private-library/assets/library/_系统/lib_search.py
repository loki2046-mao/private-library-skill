#!/usr/bin/env python3
"""
私人图书馆 CLI 检索与创作投喂工具（Schema v2 · 段落级精准切片 + 概念同义词扩展）

用法示例：
  python3 lib_search.py ingest                             # 一键转译 原书入库/ 新书并自动增量建库
  python3 lib_search.py sync                               # 增量同步 书稿库/ 变动
  python3 lib_search.py books                              # 列出全部已入库书目
  python3 lib_search.py authors                            # 列出全部作者及书目数
  python3 lib_search.py search "自由 秩序" --expand         # 段落级全文检索（支持人文概念扩展）
  python3 lib_search.py roundtable "算法异化" --books 6     # 跨书跨学科圆桌碰撞
  python3 lib_search.py lens "职场倦怠" --save              # 四维透视并写入 笔记卡片/
  python3 lib_search.py story-fuel "权力 孤独" --limit 6    # 长篇小说创作弹药检索
  python3 lib_search.py random --count 3                   # 每日书海盲盒
  python3 lib_search.py read 12 [--chunk 2]                # 阅读指定章节全文或特定切片
  python3 lib_search.py status "书名" 在读                  # 更新某本书的阅读状态（未读/在读/读完）
"""

import argparse
import json
import re
import sqlite3
import sys
import time
import zlib
from pathlib import Path

SYS_DIR = Path(__file__).resolve().parent
LIB_ROOT = SYS_DIR.parent
CORPUS_DIR = LIB_ROOT / "书稿库"
NOTES_DIR = LIB_ROOT / "笔记卡片"
DB_PATH = SYS_DIR / "私人图书馆.db"
OVERRIDES_PATH = SYS_DIR / "metadata_overrides.json"
CJK_RE = re.compile(r"([\u4e00-\u9fff\u3400-\ufaff])")

LENS_DIMENSIONS = [
    ("社会学视角", "社会、政治与人类学"),
    ("历史纵深", "历史与考古"),
    ("哲学思辨", "哲学、宗教与思想"),
    ("经济逻辑", "经济、金融与投资"),
]

STORY_FUEL_CATEGORIES = [
    "文学 · 科幻小说", "文学 · 悬疑与犯罪小说",
    "文学 · 奇幻、武侠与神话故事", "文学 · 诗歌与诗集",
    "文学 · 散文、随笔与书信", "文学 · 小说与作品集",
    "文学 · 文学研究与写作", "心理学与认知", "历史与考古", "电影、戏剧与游戏",
]


def load_synonyms() -> dict:
    if not OVERRIDES_PATH.exists():
        return {}
    try:
        return json.loads(OVERRIDES_PATH.read_text(encoding="utf-8")).get("concept_synonyms", {})
    except Exception:
        return {}


def decompress_text(blob: bytes) -> str:
    return zlib.decompress(blob).decode("utf-8")


def tok_phrase(term: str) -> str:
    safe = term.replace('"', "").strip()
    spaced = re.sub(r"\s+", " ", CJK_RE.sub(r" \1 ", safe).strip())
    return f'"{spaced}"'


def parse_tokens(raw_query: str) -> list:
    return [t.strip() for t in re.split(r"[\s,，、/]+", raw_query.strip()) if t.strip()]


def expand_tokens(tokens: list, syn_map: dict) -> tuple:
    groups, all_terms, expanded_notes = [], [], []
    for tok in tokens:
        syns = []
        if tok in syn_map:
            syns = syn_map[tok]
        else:
            for k, v in syn_map.items():
                if tok == k or (len(tok) >= 2 and (tok in k or k in tok)):
                    syns = v
                    break
        group_terms = [tok] + [s for s in syns if s != tok][:5]
        all_terms.extend(group_terms)
        if len(group_terms) > 1:
            expanded_notes.append(f"{tok} -> {'/'.join(group_terms[1:])}")
        if len(group_terms) == 1:
            groups.append(tok_phrase(group_terms[0]))
        else:
            groups.append("(" + " OR ".join(tok_phrase(g) for g in group_terms) + ")")
    return groups, list(dict.fromkeys(all_terms)), expanded_notes


def build_fts_query(raw_query: str, mode: str = "and", expand: bool = False):
    tokens = parse_tokens(raw_query)
    if not tokens:
        return "", [], []
    if expand:
        groups, all_terms, notes = expand_tokens(tokens, load_synonyms())
        joiner = " OR " if mode == "or" else " AND "
        return joiner.join(groups), all_terms, notes
    parts = [tok_phrase(t) for t in tokens]
    joiner = " OR " if mode == "or" else " AND "
    return joiner.join(parts), tokens, []


def match_anchor(line,terms,window=90):
    """Keep the hit inside a unique context window, even in rejoined long paragraphs."""
    clean=re.sub(r'^#+\s*|^>\s*','',line)
    positions=[i for term in terms if (i:=clean.lower().find(term.lower()))>=0]
    start=max(0,min(positions)-30) if positions else 0
    return clean[start:start+window]


def extract_dense_snippet(text: str, terms: list, window: int = 180) -> str:
    plain = re.sub(r"\s+", " ", text).strip()
    if len(plain) <= window * 2:
        return plain
    lower = plain.lower()
    positions = sorted(idx for t in terms if (idx := lower.find(t.lower())) != -1)
    if not positions:
        return plain[: window * 2] + "…"
    best_center, best_cnt = positions[0], 0
    for p in positions:
        cnt = sum(1 for q in positions if abs(q - p) <= window)
        if cnt > best_cnt:
            best_cnt, best_center = cnt, p
    start = max(0, best_center - window // 2)
    end = min(len(plain), start + window * 2)
    return f"{'…' if start > 0 else ''}{plain[start:end]}{'…' if end < len(plain) else ''}"


def get_conn():
    if not DB_PATH.exists():
        print(f"尚未建库：{DB_PATH}。请先放入电子书并运行 python3 lib_search.py ingest", file=sys.stderr)
        sys.exit(1)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn


def query_chunks(conn, fts_q: str, author: str = "", category: str = "", categories: list = None, book: str = "", limit: int = 40):
    sql = """
        SELECT c.id AS chunk_id, c.chapter_id, c.work_id, c.chunk_idx, c.char_start, c.text_z,
               ch.work_dir, ch.work_title, ch.author, ch.category, ch.source_format,
               ch.chapter_num, ch.title, ch.char_count, ch.rel_path,
               bm25(chunks_fts) AS score
        FROM chunks_fts
        JOIN chunks c ON c.id = chunks_fts.rowid
        JOIN chapters ch ON ch.id = c.chapter_id
        WHERE chunks_fts MATCH ?
    """
    params = [fts_q]
    if author:
        sql += " AND ch.author LIKE ?"
        params.append(f"%{author}%")
    if category:
        sql += " AND ch.category = ?"
        params.append(category)
    if categories:
        placeholders = ",".join("?" * len(categories))
        sql += f" AND ch.category IN ({placeholders})"
        params.extend(categories)
    if book:
        sql += " AND (ch.work_dir LIKE ? OR ch.work_title LIKE ?)"
        params.extend([f"%{book}%", f"%{book}%"])
    sql += " ORDER BY score LIMIT ?"
    params.append(limit)
    return conn.execute(sql, params).fetchall()


def smart_search_chunks(conn, raw_query: str, limit: int = 10, author: str = "", category: str = "",
                        categories: list = None, book: str = "", expand: bool = False, mode: str = "and",
                        unique_by: str = "chapter", oversample: int = 80):
    fts_q, terms, exp_notes = build_fts_query(raw_query, mode=mode, expand=expand)
    if not fts_q:
        return [], [], []
    rows = query_chunks(conn, fts_q, author=author, category=category, categories=categories, book=book, limit=oversample)

    if len(rows) < limit:
        if not expand:
            exp_q, exp_terms, exp_notes2 = build_fts_query(raw_query, mode="and", expand=True)
            if exp_q != fts_q:
                rows2 = query_chunks(conn, exp_q, author=author, category=category, categories=categories, book=book, limit=oversample)
                if len(rows2) > len(rows):
                    rows, terms, exp_notes = rows2, exp_terms, exp_notes2
        if len(rows) < limit and mode == "and" and len(parse_tokens(raw_query)) > 1:
            or_q, or_terms, or_notes = build_fts_query(raw_query, mode="or", expand=True)
            rows3 = query_chunks(conn, or_q, author=author, category=category, categories=categories, book=book, limit=oversample)
            seen_cids = {r["chunk_id"] for r in rows}
            rows = list(rows) + [r for r in rows3 if r["chunk_id"] not in seen_cids]
            terms = list(dict.fromkeys(terms + or_terms))
            if or_notes and not exp_notes:
                exp_notes = or_notes

    picked, seen = [], set()
    for r in rows:
        key = r["work_dir"] if unique_by == "work" else r["chapter_id"]
        if key in seen:
            continue
        seen.add(key)
        chunk_text = decompress_text(r["text_z"])
        picked.append({
            "id": r["chapter_id"],
            "chunk_id": r["chunk_id"],
            "chunk_idx": r["chunk_idx"],
            "char_start": r["char_start"],
            "book": r["work_title"],
            "work_dir": r["work_dir"],
            "author": r["author"],
            "category": r["category"],
            "format": r["source_format"],
            "title": r["title"],
            "char_count": r["char_count"],
            "rel_path": r["rel_path"],
            "snippet": extract_dense_snippet(chunk_text, terms, window=175),
            "chunk_text": chunk_text,
        })
        if len(picked) >= limit:
            break
    return picked, terms, exp_notes


def cmd_ingest(args):
    sys.path.insert(0, str(SYS_DIR))
    import ingest_books
    import build_index
    ingest_books.ingest_all(target_paths=args.paths or None, force=args.force, quiet=False)
    print("")
    build_index.sync_index(full_rebuild=args.full, quiet=False)


def cmd_sync(args):
    sys.path.insert(0, str(SYS_DIR))
    import build_index
    build_index.sync_index(full_rebuild=args.full, quiet=False)


def cmd_books(args):
    conn = get_conn()
    sql = "SELECT id, dir_name, title, author, source_format, category, read_status, chapter_count, total_chars FROM works WHERE 1=1"
    params = []
    if args.category:
        sql += " AND category = ?"
        params.append(args.category)
    if args.author:
        sql += " AND author LIKE ?"
        params.append(f"%{args.author}%")
    sql += " ORDER BY total_chars DESC"
    rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    status_map=json.loads(OVERRIDES_PATH.read_text(encoding='utf-8')).get('read_status_map',{})
    for r in rows:r['read_status']=status_map.get(r['dir_name'],status_map.get(r['title'],'未读'))
    if args.status:rows=[r for r in rows if r['read_status']==args.status]
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        print(f"共收录 {len(rows)} 本书：\n")
        for r in rows:
            print(f"- [{r['read_status']} · {r['source_format']} · {r['category']}] 《{r['title']}》— {r['author']}（{r['chapter_count']} 章 / 约 {r['total_chars']/10000:.1f} 万字）")


def cmd_authors(args):
    conn = get_conn()
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT author, COUNT(*) AS book_cnt, SUM(chapter_count) AS chap_cnt, SUM(total_chars) AS chars "
            "FROM works GROUP BY author ORDER BY book_cnt DESC, chars DESC, author"
        ).fetchall()
    ]
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        print(f"共收录 {len(rows)} 位作者：\n")
        for r in rows:
            print(f"- {r['author']}：{r['book_cnt']} 本 / {r['chap_cnt']} 章（约 {r['chars']/10000:.1f} 万字）")


def cmd_recent(args):
    conn = get_conn()
    rows = conn.execute(
        "SELECT id, work_title, author, category, title, char_count, file_mtime, rel_path "
        "FROM chapters ORDER BY file_mtime DESC, id DESC LIMIT ?",
        (args.limit,),
    ).fetchall()
    items = [
        {
            "id": r["id"], "book": r["work_title"], "author": r["author"], "category": r["category"],
            "title": r["title"], "char_count": r["char_count"],
            "updated": time.strftime("%Y-%m-%d %H:%M", time.localtime(r["file_mtime"] or 0)),
            "rel_path": r["rel_path"],
        }
        for r in rows
    ]
    if args.json:
        print(json.dumps(items, ensure_ascii=False, indent=2))
    else:
        print(f"最近入库的 {len(items)} 个章节：\n")
        for i, it in enumerate(items, 1):
            print(f"{i}. [{it['updated']}] [ID:{it['id']}] {it['author']} · 《{it['book']}》· {it['title']}（{it['char_count']}字）")


def cmd_search(args):
    conn = get_conn()
    results, _, exp_notes = smart_search_chunks(
        conn, args.query, limit=args.limit, author=args.author, category=args.category,
        book=args.book, expand=args.expand, mode=args.mode, unique_by="chapter", oversample=max(80, args.limit * 8),
    )
    if args.json:
        out = [{k: v for k, v in it.items() if k != "chunk_text"} for it in results]
        print(json.dumps({"query": args.query, "expanded": exp_notes, "results": out}, ensure_ascii=False, indent=2))
    else:
        hdr = f"段落级检索「{args.query}」共命中前 {len(results)} 章"
        if exp_notes:
            hdr += f"（概念扩展：{'; '.join(exp_notes)}）"
        print(hdr + "：\n")
        for i, item in enumerate(results, 1):
            print(f"{i}. [ID:{item['id']} · 段#{item['chunk_idx']+1}] {item['author']} · 《{item['book']}》· {item['title']}（{item['char_count']}字）")
            print(f"   命中段落：{item['snippet']}\n")


def cmd_roundtable(args):
    conn = get_conn()
    raw_hits, _, exp_notes = smart_search_chunks(
        conn, args.query, limit=args.books * 3, expand=not args.no_expand,
        mode="and", unique_by="work", oversample=240,
    )
    picked, seen_cats, used_ids = [], set(), set()
    for it in raw_hits:
        if it["category"] not in seen_cats:
            seen_cats.add(it["category"])
            picked.append(it)
            used_ids.add(it["id"])
            if len(picked) >= args.books:
                break
    for it in raw_hits:
        if len(picked) >= args.books:
            break
        if it["id"] not in used_ids:
            picked.append(it)
            used_ids.add(it["id"])

    if args.json:
        out = [{k: v for k, v in it.items() if k != "chunk_text"} for it in picked]
        print(json.dumps({"query": args.query, "expanded": exp_notes, "results": out}, ensure_ascii=False, indent=2))
    else:
        hdr = f"跨书跨学科圆桌「{args.query}」—— 聚合 {len(picked)} 本书 / {len({x['category'] for x in picked})} 个学科"
        if exp_notes:
            hdr += f"\n（概念扩展：{'; '.join(exp_notes)}）"
        print(hdr + "\n")
        for i, item in enumerate(picked, 1):
            print(f"{i}. [{item['author']} · {item['category']}] 《{item['book']}》· {item['title']} [ID:{item['id']} · 段#{item['chunk_idx']+1}]")
            print(f"   核心切片：{item['snippet']}\n")


def cmd_lens(args):
    conn = get_conn()
    dims_out, all_exp = [], []
    for label, cat in LENS_DIMENSIONS:
        hits, _, exp_notes = smart_search_chunks(
            conn, args.topic, limit=args.per_dim, category=cat, expand=True,
            mode="and", unique_by="work", oversample=80,
        )
        all_exp.extend(exp_notes)
        dims_out.append({
            "dimension": label,
            "category": cat,
            "hits": [{k: v for k, v in h.items() if k != "chunk_text"} for h in hits],
        })
    all_exp = list(dict.fromkeys(all_exp))

    saved_path = None
    if args.save:
        NOTES_DIR.mkdir(parents=True, exist_ok=True)
        today = time.strftime("%Y-%m-%d")
        safe_topic = re.sub(r"[\\/:*?\"<>|\s]+", "-", args.topic.strip())[:32]
        saved_path = NOTES_DIR / f"{today}-四维透视-{safe_topic}.md"
        md = [
            "---",
            f"created: {today}",
            f"topic: {args.topic}",
            "tags: [私人图书馆, 四维透视]",
            "---",
            "",
            f"# 四维透视：{args.topic}",
            "",
        ]
        for d in dims_out:
            md.append(f"## {d['dimension']}（{d['category']}）")
            md.append("")
            if not d["hits"]:
                md.append("- （该维度暂无直接命中，可继续扩充藏书或换近义概念词）")
            for h in d["hits"]:
                md.append(f"- **{h['author']} · 《{h['book']}》· {h['title']}** [ID:{h['id']}]")
                md.append(f"  - 切片摘记：{h['snippet']}")
            md.append("")
        saved_path.write_text("\n".join(md), encoding="utf-8")

    if args.json:
        print(json.dumps({"topic": args.topic, "expanded": all_exp, "dimensions": dims_out, "saved": str(saved_path) if saved_path else None}, ensure_ascii=False, indent=2))
    else:
        print(f"四维评论透视「{args.topic}」\n")
        for d in dims_out:
            print(f"### {d['dimension']}（{d['category']}）")
            for h in d["hits"]:
                print(f"  - {h['author']} · 《{h['book']}》· {h['title']} [ID:{h['id']} · 段#{h['chunk_idx']+1}]")
                print(f"    {h['snippet']}")
            if not d["hits"]:
                print("  （暂无直接命中）")
            print()
        if saved_path:
            print(f"已写入灵感卡片：{saved_path}")


def cmd_story_fuel(args):
    conn = get_conn()
    hits, _, exp_notes = smart_search_chunks(
        conn, args.topic, limit=args.limit, categories=STORY_FUEL_CATEGORIES, expand=True,
        mode="and", unique_by="work", oversample=160,
    )
    saved_path = None
    if args.save:
        NOTES_DIR.mkdir(parents=True, exist_ok=True)
        today = time.strftime("%Y-%m-%d")
        safe_topic = re.sub(r"[\\/:*?\"<>|\s]+", "-", args.topic.strip())[:32]
        saved_path = NOTES_DIR / f"{today}-小说弹药-{safe_topic}.md"
        md = [
            "---",
            f"created: {today}",
            f"topic: {args.topic}",
            "tags: [私人图书馆, 小说弹药]",
            "---",
            "",
            f"# 小说创作弹药：{args.topic}",
            "",
        ]
        for h in hits:
            md.append(f"- **[{h['category']}] {h['author']} · 《{h['book']}》· {h['title']}** [ID:{h['id']}]")
            md.append(f"  - 质感切片：{h['snippet']}")
        saved_path.write_text("\n".join(md), encoding="utf-8")

    if args.json:
        out = [{k: v for k, v in h.items() if k != "chunk_text"} for h in hits]
        print(json.dumps({"topic": args.topic, "expanded": exp_notes, "results": out, "saved": str(saved_path) if saved_path else None}, ensure_ascii=False, indent=2))
    else:
        print(f"小说创作弹药「{args.topic}」\n")
        for i, h in enumerate(hits, 1):
            print(f"{i}. [{h['author']} · {h['category']}] 《{h['book']}》· {h['title']} [ID:{h['id']} · 段#{h['chunk_idx']+1}]")
            print(f"   质感切片：{h['snippet']}\n")
        if saved_path:
            print(f"已写入灵感卡片：{saved_path}")


def cmd_random(args):
    conn = get_conn()
    sql = "SELECT id, work_title, author, category, title, char_count, excerpt, rel_path FROM chapters WHERE char_count >= 200"
    params = []
    if args.category:
        sql += " AND category = ?"
        params.append(args.category)
    if args.author:
        sql += " AND author LIKE ?"
        params.append(f"%{args.author}%")
    sql += " ORDER BY RANDOM() LIMIT ?"
    params.append(args.count)
    rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        print("今日书海盲盒：\n")
        for i, r in enumerate(rows, 1):
            print(f"{i}. [ID:{r['id']}] {r['author']} · 《{r['work_title']}》· {r['title']}（{r['char_count']}字）")
            print(f"   摘录：{r['excerpt']}\n")


def cmd_read(args):
    conn = get_conn()
    r = conn.execute(
        "SELECT id, work_title, author, category, source_format, title, char_count, rel_path FROM chapters WHERE id = ?",
        (args.chapter_id,),
    ).fetchone()
    if not r:
        print(f"未找到章节 ID: {args.chapter_id}", file=sys.stderr)
        sys.exit(1)

    if args.chunk is not None:
        c = conn.execute(
            "SELECT text_z FROM chunks WHERE chapter_id=? AND chunk_idx=?",
            (args.chapter_id, max(0, args.chunk - 1)),
        ).fetchone()
        if not c:
            print(f"未找到第 {args.chunk} 个段落切片。", file=sys.stderr)
            sys.exit(1)
        body = decompress_text(c["text_z"])
    else:
        fpath = CORPUS_DIR / r["rel_path"]
        body = fpath.read_text(encoding="utf-8", errors="ignore") if fpath.exists() else ""

    if args.json:
        d = dict(r)
        d["body"] = body
        print(json.dumps(d, ensure_ascii=False, indent=2))
    else:
        print(f"# {r['title']}\n")
        print(f"- 作者：{r['author']} ｜ 书名：《{r['work_title']}》（{r['category']} · {r['source_format']}）")
        print(f"- 字数：{r['char_count']} 字 ｜ 本地路径：书稿库/{r['rel_path']}\n")
        if args.max_chars and len(body) > args.max_chars:
            body = body[: args.max_chars] + "\n\n...（已截断，加 --max-chars 0 查看全文）"
        print(body)


def cmd_status(args):
    from status_store import set_status
    set_status(SYS_DIR.parent, args.book, args.state)
    sys.path.insert(0, str(SYS_DIR))
    import build_index
    build_index.sync_index(full_rebuild=False, quiet=False)
    print(f"已更新《{args.book}》阅读状态为：{args.state}")


def main():
    parser = argparse.ArgumentParser(description="私人图书馆本地转译、索引与跨书检索工具")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_scan = sub.add_parser("discover", help="只读发现所有用户目录及已挂载数据卷中的电子书")
    p_scan.add_argument("roots", nargs="*", help="可选：仅扫描指定目录")
    def do_discover(args):
        import discover_books
        discover_books.main(args.roots)
    p_scan.set_defaults(func=do_discover)

    p_in = sub.add_parser("ingest", help="一键转译 原书入库/ 新书并同步索引")
    p_in.add_argument("paths", nargs="*", help="可选：指定单本电子书或目录")
    p_in.add_argument("--force", action="store_true", help="强制重新转译")
    p_in.add_argument("--full", action="store_true", help="强制全量重建索引")
    p_in.set_defaults(func=cmd_ingest)

    p_sync = sub.add_parser("sync", help="增量同步 书稿库/ 章节变动")
    p_sync.add_argument("--full", action="store_true")
    p_sync.set_defaults(func=cmd_sync)

    p_bk = sub.add_parser("books", help="列出全部藏书")
    p_bk.add_argument("--author", default="")
    p_bk.add_argument("--category", default="")
    p_bk.add_argument("--status", default="", choices=["", "未读", "在读", "读完"])
    p_bk.add_argument("--json", action="store_true")
    p_bk.set_defaults(func=cmd_books)

    p_au = sub.add_parser("authors", help="列出全部作者")
    p_au.add_argument("--json", action="store_true")
    p_au.set_defaults(func=cmd_authors)

    p_rec = sub.add_parser("recent", help="查看最近入库章节")
    p_rec.add_argument("--limit", type=int, default=15)
    p_rec.add_argument("--json", action="store_true")
    p_rec.set_defaults(func=cmd_recent)

    p_s = sub.add_parser("search", help="段落级全文检索")
    p_s.add_argument("query")
    p_s.add_argument("--limit", type=int, default=10)
    p_s.add_argument("--author", default="")
    p_s.add_argument("--category", default="")
    p_s.add_argument("--book", default="")
    p_s.add_argument("--expand", action="store_true")
    p_s.add_argument("--mode", choices=["and", "or"], default="and")
    p_s.add_argument("--json", action="store_true")
    p_s.set_defaults(func=cmd_search)

    p_rt = sub.add_parser("roundtable", help="跨书跨学科圆桌检索")
    p_rt.add_argument("query")
    p_rt.add_argument("--books", type=int, default=6)
    p_rt.add_argument("--no-expand", action="store_true")
    p_rt.add_argument("--json", action="store_true")
    p_rt.set_defaults(func=cmd_roundtable)

    p_lens = sub.add_parser("lens", help="四维透视（社会学/历史/哲学/经济）")
    p_lens.add_argument("topic")
    p_lens.add_argument("--per-dim", type=int, default=2)
    p_lens.add_argument("--save", action="store_true")
    p_lens.add_argument("--json", action="store_true")
    p_lens.set_defaults(func=cmd_lens)

    p_sf = sub.add_parser("story-fuel", help="长篇小说创作弹药检索")
    p_sf.add_argument("topic")
    p_sf.add_argument("--limit", type=int, default=6)
    p_sf.add_argument("--save", action="store_true")
    p_sf.add_argument("--json", action="store_true")
    p_sf.set_defaults(func=cmd_story_fuel)

    p_rd = sub.add_parser("random", help="每日书海盲盒")
    p_rd.add_argument("--author", default="")
    p_rd.add_argument("--category", default="")
    p_rd.add_argument("--count", type=int, default=3)
    p_rd.add_argument("--json", action="store_true")
    p_rd.set_defaults(func=cmd_random)

    p_r = sub.add_parser("read", help="阅读指定章节全文或段落切片")
    p_r.add_argument("chapter_id", type=int)
    p_r.add_argument("--max-chars", type=int, default=0)
    p_r.add_argument("--chunk", type=int, default=None)
    p_r.add_argument("--json", action="store_true")
    p_r.set_defaults(func=cmd_read)

    p_st = sub.add_parser("status", help="更新某本书的阅读状态")
    p_st.add_argument("book", help="书名（与书稿库文件夹名一致）")
    p_st.add_argument("state", choices=["未读", "在读", "读完"])
    p_st.set_defaults(func=cmd_status)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
