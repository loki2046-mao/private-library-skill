import json,hashlib
class ChapterLabels:
 def __init__(self,root):self.root=root;self.cache={}
 def entries(self):
  p=self.root/'_系统/chapter-labels.json'
  return json.loads(p.read_text()).get('chapters',{}) if p.exists() else {}
 def valid(self,entry):
  p=self.root/'书稿库'/entry['rel_path']
  try:
   st=p.stat();sig=(str(p),st.st_mtime_ns,st.st_size,entry['sha256'])
   if sig not in self.cache:self.cache[sig]=hashlib.sha256(p.read_bytes()).hexdigest()==entry['sha256']
   return self.cache[sig]
  except OSError:return False
 def title(self,entries,cid,old,rel):
  e=entries.get(str(cid))
  return e['title'] if e and e['old_title']==old and e['rel_path']==rel and self.valid(e) else old
