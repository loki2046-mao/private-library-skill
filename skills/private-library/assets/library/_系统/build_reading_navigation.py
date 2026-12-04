"""Read existing local TOCs; write display-only navigation, never alter books/index."""
import collections,json,re,sqlite3,unicodedata,zipfile,xml.etree.ElementTree as ET
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent

def key(s):return ''.join(c for c in unicodedata.normalize('NFKC',s) if c.isalnum()).lower()
def source_outline(path):
    if path.suffix.lower()=='.pdf':
        import fitz
        with fitz.open(path) as doc:return [(lv,t) for lv,t,*_ in doc.get_toc()]
    if path.suffix.lower()!='.epub':return []
    z=zipfile.ZipFile(path) if path.is_file() else None
    names=z.namelist() if z else [str(p.relative_to(path)) for p in path.rglob('*') if p.is_file()]
    def read(n):return z.read(n) if z else (path/n).read_bytes()
    try:
        ncx=next((n for n in names if n.lower().endswith('.ncx')),None)
        out=[]
        if ncx:
            root=ET.fromstring(read(ncx))
            def walk(el,level):
                for child in el:
                    tag=child.tag.split('}')[-1]
                    if tag=='navPoint':
                        label=child.find('./{*}navLabel/{*}text')
                        if label is not None:out.append((level,''.join(label.itertext()).strip()))
                        walk(child,level+1)
                    elif tag=='navMap':walk(child,level)
            walk(root,1)
            if out:return out
        for name in names:
            if not name.lower().endswith(('.xhtml','.html')) or 'nav' not in name.lower():continue
            try:root=ET.fromstring(read(name))
            except ET.ParseError:continue
            for nav in root.findall('.//{*}nav'):
                if 'toc' not in ' '.join(nav.attrib.values()).lower():continue
                def walknav(el,lv=0):
                    for child in el:
                        tag=child.tag.split('}')[-1]
                        if tag=='a':out.append((max(1,lv),''.join(child.itertext()).strip()))
                        else:walknav(child,lv+(tag=='ol'))
                walknav(nav)
            if out:return out
        return out
    finally:
        if z:z.close()

def match_parents(chapters,outline):
    # Only unique exact normalized titles map source nodes to current IDs.
    by=collections.defaultdict(list)
    for i,c in enumerate(chapters):by[key(c['title'])].append(i)
    counts=collections.Counter(key(t) for _,t in outline)
    stack=[];parents={};last=-1
    for lv,title in outline:
        while stack and stack[-1][0]>=lv:stack.pop()
        hits=by.get(key(title),[])
        idx=hits[0] if len(hits)==1 and counts[key(title)]==1 else None
        # Stale outline order cannot re-parent the current physical sequence.
        if idx is not None and idx>last:
            parent=next((x[1] for x in reversed(stack) if x[1] is not None and x[1]<idx),None)
            if parent is not None:parents[str(chapters[idx]['id'])]=chapters[parent]['id']
            last=idx
        else:idx=None
        stack.append((lv,idx))
    # Parent spans must be contiguous; never reorder unassigned siblings.
    active=[];safe={}
    for c in chapters:
        cid=c['id'];par=parents.get(str(cid))
        if par in active:
            active=active[:active.index(par)+1];safe[str(cid)]=par
        else:active=[]
        active.append(cid)
    return safe

def main():
    for name in ('正文目录补齐','书架体验升级'):(ROOT/'_系统'/name).mkdir(exist_ok=True)
    c=sqlite3.connect((ROOT/'_系统/私人图书馆.db').as_uri()+'?mode=ro',uri=True);c.row_factory=sqlite3.Row
    result={'version':1,'works':{}};report=[]
    for w in c.execute('select * from works'):
        chapters=[dict(r) for r in c.execute('select id,title from chapters where work_id=? order by chapter_num,id',(w['id'],))]
        meta=json.loads((ROOT/'书稿库'/w['dir_name']/'book.json').read_text());method=meta.get('chapter_structure',{}).get('method','')
        nav={'parents':{},'mode':'pages' if method=='physical_pages' else 'sections','method':method}
        p=Path(meta.get('cached_source_file') or meta.get('source_file') or '/nonexistent')
        try:
            # No hydration, protected Books access, or conversion on this pass.
            if '/Library/Group Containers/' not in str(p) and '/Library/Mobile Documents/' not in str(p) and p.exists() and not (getattr(p.stat(),'st_flags',0)&0x40000000):
                nav['parents']=match_parents(chapters,source_outline(p))
        except Exception as e:nav['source_note']=type(e).__name__
        if nav['parents']:nav['mode']='hierarchy'
        result['works'][str(w['id'])]=nav
        report.append({'id':w['id'],'mode':nav['mode'],'parent_links':len(nav['parents'])})
    from body_navigation import apply_reviewed
    body_report=apply_reviewed(ROOT,result)
    (ROOT/'_系统/正文目录补齐/应用结果.json').write_text(json.dumps(body_report,ensure_ascii=False,indent=2))
    report=[{'id':int(wid),'mode':nav['mode'],'parent_links':len(nav['parents']),'basis':nav.get('basis','source_outline')} for wid,nav in result['works'].items()]
    (ROOT/'_系统/reading-navigation.json').write_text(json.dumps(result,ensure_ascii=False,separators=(',',':')))
    (ROOT/'_系统/reading-navigation.js').write_text('window.READING_NAVIGATION='+json.dumps(result,ensure_ascii=False,separators=(',',':'))+';')
    (ROOT/'_系统/书架体验升级/目录来源报告.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(collections.Counter(x['mode'] for x in report),sum(x['parent_links'] for x in report))
if __name__=='__main__':main()
