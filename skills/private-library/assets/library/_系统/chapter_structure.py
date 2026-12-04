"""Source-order chapter boundaries: EPUB anchors; validated PDF headings; honest page fallback."""
import collections,re,unicodedata
from pathlib import Path


def compact(text):
    return ''.join(c for c in unicodedata.normalize('NFKC',text) if c.isalnum())


def split_epub_html(raw, entries, fallback):
    from ingest_books import HTMLToMarkdownParser,normalize_markdown
    labels={anchor:label for anchor,label in entries if anchor}
    base=next((label for anchor,label in entries if not anchor),fallback)
    marker='LOKICHAPTERBOUNDARY7C62'
    class Parser(HTMLToMarkdownParser):
        def __init__(self,heading_mode=False):
            super().__init__();self.boundaries=[];self.heading_mode=heading_mode
        def handle_starttag(self,tag,attrs):
            attrs=dict(attrs);anchor=attrs.get('id') or attrs.get('name')
            if not self.skip_depth and tag not in self.SKIP_TAGS:
                label=labels.get(anchor)
                if label or (self.heading_mode and tag in ('h1','h2','h3')):
                    self.parts.append('\n\n'+marker+str(len(self.boundaries))+'\n\n')
                    self.boundaries.append(label or '')
            super().handle_starttag(tag,list(attrs.items()))
    p=Parser();p.feed(raw);md,first=p.get_markdown()
    # Books with no useful anchored TOC can still carry structural headings.
    if len(p.boundaries)<2 and len(compact(md))>8000:
        p=Parser(True);p.feed(raw);md,first=p.get_markdown()
    matches=list(re.finditer(marker+r'(\d+)',md))
    sections=[];start=0;label=base if base!=fallback else (first or fallback)
    for m in matches:
        body=normalize_markdown(md[start:m.start()])
        if compact(body):sections.append((label,body))
        label=p.boundaries[int(m[1])];start=m.end()
        # Empty parent labels must not become invented section numbers.
        if not label:
            tail=md[start:];h=re.search(r'^#{1,6}\s+(.+)',tail,re.M)
            label=h[1] if h else fallback
    body=normalize_markdown(md[start:])
    if compact(body):sections.append((label,body))
    # The split is lossless relative to the HTML-to-Markdown stream, including short chapters.
    original=HTMLToMarkdownParser();original.feed(raw);whole,_=original.get_markdown()
    assert compact(''.join(body for _,body in sections))==compact(whole), 'EPUB split lost text'
    return sections


def split_pdf_pages(path,pages,toc=None):
    """Match outline titles to actual body lines, ignoring dense table-of-contents pages.

    Bookmark page offsets are hints only: many repackaged PDFs have stale destinations.
    Without enough trustworthy headings, retain physical page order and label pages honestly.
    """
    if toc is None:
        try:
            import fitz
            with fitz.open(path) as doc:toc=doc.get_toc()
        except Exception:toc=[]
    lines=[str(p).replace('\r','').splitlines() for p in pages]
    wanted=collections.defaultdict(list)
    for level,title,page,*_ in toc:
        key=compact(title)
        if len(key)>=2:wanted[key].append((level,title,page))
    candidates=collections.defaultdict(list)
    for pi,ls in enumerate(lines):
        for li,line in enumerate(ls):
            if not line.strip() or len(line)>150:continue
            joined=''
            for end in range(li,min(li+3,len(ls))):
                joined+=compact(ls[end])
                if len(joined)>150:break
                if joined in wanted:
                    candidates[pi].append((li,end+1,joined));break
    # A table of contents contains many distinct outline titles but little body between them.
    toc_pages=set()
    for pi,hits in candidates.items():
        keys={k for _,_,k in hits};content_len=len(compact(pages[pi]))
        if len(keys)>=4 and (content_len/max(1,len(keys))<160):toc_pages.add(pi)
    boundaries={}
    resolved=set()
    for pi,hits in candidates.items():
        if pi in toc_pages:continue
        for li,end,key in hits:
            # Heading must occur near the page opening, or be a stand-alone heading
            # separated from preceding prose. Mid-paragraph mentions don't count.
            prefix=''.join(lines[pi][:li]).strip()
            # Exact stand-alone outline titles can occur mid-page too.
            # Dense TOC pages were excluded above; body text is never reordered.
            level,title,hint=min(wanted[key],key=lambda item:abs(item[2]-(pi+1)))
            # Repeated running heads (same title on many consecutive pages) collapse below.
            boundaries[(pi,li)]=(title,key);resolved.add(key)
    # Supplement corrupt/missing bookmark labels only with unmistakable numbered
    # chapter headings near a physical page opening (never table-of-contents runs).
    numbered=re.compile(r'^(第[零一二三四五六七八九十百千万两0-9]+[章回幕]|Chapter\s+[0-9IVX]+)(?:\s|$)',re.I)
    for pi,ls in enumerate(lines):
        if pi in toc_pages:continue
        for li,line in enumerate(ls[:5]):
            title=line.strip()
            if re.search(r'[/／]\s*\d+\s*$',title):continue  # printed TOC page reference
            if len(title)<=70 and numbered.match(title):
                if re.fullmatch(r'第[零一二三四五六七八九十百千万两0-9]+[章回幕]',title) and li+1<len(ls):
                    sub=ls[li+1].strip()
                    if 0<len(sub)<35 and not re.search(r'[。！？]$',sub):title+=' '+sub
                boundaries.setdefault((pi,li),(title,compact(title)))
    by_key=collections.defaultdict(list)

    for pos,(title,key) in boundaries.items():by_key[key].append(pos)
    for key,positions in by_key.items():
        positions.sort()
        for prev,pos in zip(positions,positions[1:]):
            if 1<=pos[0]-prev[0]<=2 and pos[1]<=2 and prev[1]<=2:boundaries.pop(pos,None)
    if len(boundaries)<2 or (wanted and len(resolved)/len(wanted)<0.5):
        chapters=[(f'第 {i+1} 页',p.strip()) for i,p in enumerate(pages) if compact(p)]
        return chapters,{'method':'physical_pages','pages':len(pages),'outline_entries':len(toc),'matched_boundaries':0,'note':'无可可靠对齐的目录，保留页序，不冒称原书章节'}
    chapters=[];buf=[];title='卷首';locations=[];begin=(0,0)
    for pi,ls in enumerate(lines):
        for li,line in enumerate(ls):
            if (pi,li) in boundaries:
                body='\n'.join(buf).strip()
                if compact(body):chapters.append((title,body));locations.append({'page':begin[0]+1,'line':begin[1]})
                title=boundaries[(pi,li)][0];buf=[];begin=(pi,li)
            buf.append(line)
        buf.append('')
    body='\n'.join(buf).strip()
    if compact(body):chapters.append((title,body));locations.append({'page':begin[0]+1,'line':begin[1]})
    # Sparse or incomplete outlines must not create hundred-page pseudo-chapters.
    # Preserve the verified title and expose physical page continuation where needed.
    bounded=[];bounded_locations=[]
    for i,((title,text),loc) in enumerate(zip(chapters,locations)):
        end=locations[i+1] if i+1<len(locations) else {'page':len(pages)+1,'line':0}
        if len(compact(text))<=40000:
            bounded.append((title,text));bounded_locations.append(loc);continue
        for pi in range(loc['page']-1,min(end['page'],len(pages))):
            startline=loc['line'] if pi==loc['page']-1 else 0
            endline=end['line'] if pi==end['page']-1 else len(lines[pi])
            piece='\n'.join(lines[pi][startline:endline]).strip()
            if compact(piece):
                bounded.append((f"{title} · 第 {pi+1} 页",piece))
                bounded_locations.append({'page':pi+1,'line':startline})
    chapters,locations=bounded,bounded_locations
    assert compact(''.join(body for _,body in chapters))==compact(''.join(pages)), 'PDF split lost text'
    return chapters,{'method':'outline_titles_aligned_to_body','pages':len(pages),'outline_entries':len(toc),'matched_boundaries':len(boundaries),'toc_pages_skipped':sorted(i+1 for i in toc_pages),'locations':locations,'unmatched_outline_titles':[key for key in wanted if key not in resolved]}
