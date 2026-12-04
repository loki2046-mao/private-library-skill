import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"skills/private-library/assets/library/_系统"))
import unittest,tempfile,json,hashlib,sqlite3
from pathlib import Path
from body_corrections import BodyCorrections
from build_chapter_labels import reviewed_label
class RepairsTest(unittest.TestCase):
 def test_long_paragraph_anchor_contains_actual_hit(self):
  from lib_search import match_anchor
  text='此前的叙述。'*60+'蜂箱更整洁，更清晰。'+'后续的解释。'*30
  anchor=match_anchor(text,['蜂箱更整洁'])
  self.assertIn('蜂箱更整洁',anchor);self.assertLessEqual(len(anchor),90);self.assertEqual(text.count(anchor),1)

 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.r=Path(self.tmp.name);(self.r/'_系统').mkdir();(self.r/'书稿库').mkdir();self.raw='# 卷首\n\n- 章节序号：1\n\n产生子一次旅行。\n\n市场需要的到底是什么？';self.p=self.r/'书稿库/a.md';self.p.write_text(self.raw)
  self.entry={'rel_path':'a.md','sha256':hashlib.sha256(self.raw.encode()).hexdigest(),'replacements':[{'old':'产生子一次','new':'产生于一次'}]};self.save();self.c=BodyCorrections(self.r)
 def save(self): (self.r/'_系统/body-corrections.json').write_text(json.dumps({'chapters':{'1':self.entry}}))
 def tearDown(self):self.tmp.cleanup()
 def test_exact_patch_preserves_file(self):
  self.assertIn('产生于一次',self.c.corrected('a.md',self.raw));self.assertEqual(self.p.read_text(),self.raw)
 def test_stale_and_wrong_path_ignored(self):
  self.assertEqual(self.c.corrected('a.md',self.raw+'changed'),self.raw+'changed');self.assertEqual(self.c.corrected('b.md',self.raw),self.raw)
 def test_ambiguous_patch_rejected_atomically(self):
  self.entry['replacements'].append({'old':'不存在','new':'不应改'});self.save();self.assertEqual(self.c.corrected('a.md',self.raw),self.raw)
 def test_corrected_search_uses_same_fts_semantics(self):
  active=[({'id':1,'work_id':1},'产生于一次旅行。市场需要的到底是什么？')]
  self.assertTrue(self.c.search_rows(active,'"产 生 于"'));self.assertFalse(self.c.search_rows(active,'"产 生 子"'));self.assertFalse(self.c.search_rows(active,'"产 生 于" AND "不 存 在"'))
 def test_reviewed_title_guard(self):
  e={"1":{**self.entry,'old_title':'第 1 节','title':'序言','reason':'source'}};c={'id':1,'title':'第 1 节','rel_path':'a.md'}
  self.assertEqual(reviewed_label(c,self.raw,e)[0],'序言');self.assertIsNone(reviewed_label(c,self.raw+'x',e));self.assertIsNone(reviewed_label({**c,'title':'另一个标题'},self.raw,e))
if __name__=='__main__':unittest.main()
