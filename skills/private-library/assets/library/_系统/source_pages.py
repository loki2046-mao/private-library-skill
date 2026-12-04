"""Read-only page images for explicitly reviewed OCR failures; no arbitrary file routes."""
import json,hashlib
from pathlib import Path
class SourcePages:
 def __init__(self,root):self.root=root;self.verified={}
 def entry(self,work_id):
  p=self.root/'_系统/source-page-reviews.json'
  if not p.exists():return None
  e=json.loads(p.read_text()).get('works',{}).get(str(work_id))
  if not e:return None
  source=(self.root/e['source_rel']).resolve()
  if not source.is_relative_to((self.root/'原书入库').resolve()) or source.suffix.lower()!='.pdf':raise ValueError('原页来源无效')
  st=source.stat();sig=(str(source),st.st_size,st.st_mtime_ns,e['sha256'])
  if sig not in self.verified:self.verified={sig:hashlib.sha256(source.read_bytes()).hexdigest()==e['sha256']}
  if not self.verified[sig]:raise ValueError('原书已变化，请重新核对原页')
  return e,source
 def info(self,work_id):
  found=self.entry(work_id)
  if not found:return None
  e,_=found
  return dict(work_id=work_id,total=e['pages'],reason=e['reason'])
 def render(self,work_id,page):
  found=self.entry(work_id)
  if not found:raise FileNotFoundError('未启用原页核对')
  e,source=found
  if not 1<=page<=e['pages']:raise ValueError('原页页码超出范围')
  import fitz
  with fitz.open(source) as doc:
   if len(doc)!=e['pages']:raise ValueError('原页数量已变化')
   p=doc[page-1];scale=min(2.4,2000/max(p.rect.width,p.rect.height));return p.get_pixmap(matrix=fitz.Matrix(scale,scale),alpha=False).tobytes('jpeg',jpg_quality=88)
