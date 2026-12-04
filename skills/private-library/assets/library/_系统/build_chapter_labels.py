"""Evidence-based display labels. Original manuscripts and index remain untouched."""
import sqlite3,re,json,hashlib,collections
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
PLACE=re.compile(r'^第\s*\d+\s*节$')
def norm(s):return re.sub(r'[\s#*]','',s)
def content(raw):return re.split(r'- 章节序号：[^\n]*\n',raw,maxsplit=1)[-1].strip()
def infer(title,body,toc):
 lines=[x.strip() for x in body.splitlines() if x.strip()];a=lines[0] if lines else '';plain=re.sub(r'^#{1,6}\s+','',a).strip('* ')
 if not PLACE.fullmatch(title) and len(title)<=100:return None
 note=re.fullmatch(r'\[←(\d+)\]',a)
 if note:return ('注释 '+note[1],'explicit_note_return_marker')
 if not body:return ('空白页（无可提取文字）','empty_extracted_body')
 if plain in ['目录','目 录','总目录','目　录','版权信息','版权页','扉页','封面','致谢','后记','译者后记','参考文献','Contents','Table of Contents','Resources','实用资料','推荐书单']:return (plain,'explicit_frontmatter_heading')
 if a=='返回总目录' and len(body)<40:return ('返回总目录（导航页）','navigation_only')
 if len(plain)<=65 and re.match(r'^(第[一二三四五六七八九十百零〇\d]+[章部篇卷幕节]|尾声[\s一二]|【[^】]+】$|·[^·]+·$)',plain) and not re.search(r'[。；！？]',plain):return (plain.strip('·'),'explicit_numbered_heading')
 if 2<=len(plain)<=65 and norm(plain) in toc:return (plain,'matched_internal_contents')
 if re.match(r'^#{1,6}\s+\S',a) and 2<=len(plain)<=60 and not re.search(r'[。；！？]',plain):return (plain,'explicit_markdown_heading')
 if len(body)<500 and 2<=len(plain)<=60 and len(lines)>1 and any(re.search(r'(著|译|编)\s*$',x) for x in lines[1:4]) and not re.search(r'[。；！？]',plain):return (plain+'（扉页）','title_page_with_author')
 if plain.startswith('献给') and len(body)<400:return ('献词','explicit_dedication')
 return None

def reviewed_label(c,raw,entries):
 e=entries.get(str(c['id']))
 if e and e['old_title']==c['title'] and e['rel_path']==c['rel_path'] and hashlib.sha256(raw.encode()).hexdigest()==e['sha256']:
  return e['title'],e['reason']
 return None

def main():
 (ROOT/"_系统/标题与正文修复").mkdir(exist_ok=True)
 db=sqlite3.connect((ROOT/'_系统/私人图书馆.db').as_uri()+'?mode=ro',uri=True);db.row_factory=sqlite3.Row;labels={};counts=collections.Counter();unchanged=[]
 op=ROOT/'_系统/source-label-overrides.json';reviewed=json.loads(op.read_text()).get('chapters',{}) if op.exists() else {}
 for w in db.execute('select id,title from works'):
  cs=[dict(c) for c in db.execute('select id,title,rel_path from chapters where work_id=? order by chapter_num,id',(w['id'],))];raws={};toc=set()
  for c in cs:
   raw=(ROOT/'书稿库'/c['rel_path']).read_text();raws[c['id']]=raw;b=content(raw)
   if re.match(r'^(?:#+\s*)?(?:目录|目\s*录|总目录|Contents|Table of Contents)(?:\s|$)',b,re.I) and len(b)<35000:
    toc.update(norm(x) for x in b.splitlines() if 2<=len(x.strip())<=65)
  for c in cs:
   got=reviewed_label(c,raws[c['id']],reviewed) or infer(c['title'],content(raws[c['id']]),toc)
   if not got:
    if PLACE.fullmatch(c['title']):unchanged.append({'id':c['id'],'work_id':w['id'],'title':w['title'],'reason':'未找到可直接采用的独立标题证据'})
    continue
   title,reason=got;p=ROOT/'书稿库'/c['rel_path'];st=p.stat()
   labels[str(c['id'])]={'title':title,'old_title':c['title'],'rel_path':c['rel_path'],'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'mtime_ns':st.st_mtime_ns,'size':st.st_size,'reason':reason,'work_id':w['id']};counts[reason]+=1
 payload={'version':1,'chapters':labels}
 (ROOT/'_系统/chapter-labels.json').write_text(json.dumps(payload,ensure_ascii=False,indent=2))
 (ROOT/'_系统/chapter-labels.js').write_text('window.CHAPTER_LABELS='+json.dumps(payload,ensure_ascii=False,separators=(',',':'))+';')
 (ROOT/'_系统/标题与正文修复/未确定标题.json').write_text(json.dumps(unchanged,ensure_ascii=False,indent=2))
 print(len(labels),dict(counts),'未确定',len(unchanged))
if __name__=='__main__':main()
