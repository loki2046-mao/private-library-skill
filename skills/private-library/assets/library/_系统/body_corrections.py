"""Hash-guarded, visually verified OCR corrections, without changing manuscripts."""
import hashlib,json,sqlite3,re
from build_chapter_labels import content
from build_index import split_into_chunks,tokenize_for_fts
class BodyCorrections:
 def __init__(self,root):self.root=root
 def entries(self):
  p=self.root/'_系统/body-corrections.json'
  return json.loads(p.read_text()).get('chapters',{}) if p.exists() else {}
 def corrected(self,rel,raw):
  e=next((e for e in self.entries().values() if e['rel_path']==rel),None)
  if not e or hashlib.sha256(raw.encode()).hexdigest()!=e['sha256']:return raw
  for x in e['replacements']:
   if raw.count(x['old'])!=1:return raw  # refuse the complete patch if any evidence drifted
  for x in e['replacements']:raw=raw.replace(x['old'],x['new'],1)
  return raw
 def active(self,db):
  result=[]
  for cid,e in self.entries().items():
   ch=db.execute('select * from chapters where id=? and rel_path=?',(int(cid),e['rel_path'])).fetchone()
   if not ch:continue
   p=(self.root/'书稿库'/e['rel_path']).resolve()
   if not p.is_relative_to((self.root/'书稿库').resolve()):continue
   raw=p.read_text();new=self.corrected(e['rel_path'],raw)
   if raw!=new:result.append((dict(ch),content(new)))
  return result
 def search_rows(self,active,fq):
  # Same tokenizer, chunking and MATCH semantics as the persistent search index.
  # A tiny disposable index replaces only the reviewed chapters.
  with sqlite3.connect(':memory:') as db:
   db.execute('create virtual table corrected using fts5(text_tok)');rows={}
   for ch,body in active:
    for idx,(start,text) in enumerate(split_into_chunks(body)):
     rowid=len(rows)+1;db.execute('insert into corrected(rowid,text_tok) values (?,?)',(rowid,tokenize_for_fts(text)))
     rows[rowid]={**ch,'chunk_idx':idx,'char_start':start,'corrected_text':text}
   return [{**rows[rid],'score':score} for rid,score in db.execute('select rowid,bm25(corrected) from corrected where corrected match ? order by bm25(corrected)',(fq,))]
