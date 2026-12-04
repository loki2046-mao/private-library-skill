import hashlib,json,shutil,sqlite3,subprocess,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
SKILL=ROOT/'skills/private-library'
class InstallTests(unittest.TestCase):
 def run_script(self,*args):return subprocess.run([sys.executable,*map(str,args)],check=True,capture_output=True,text=True)
 def test_install_sync_upgrade_preserves_data(self):
  with tempfile.TemporaryDirectory() as td:
   dst=Path(td)/'Library with spaces'
   self.run_script(SKILL/'scripts/init_library.py',dst,'--demo')
   db=dst/'_系统/私人图书馆.db'
   def rows():
    with sqlite3.connect(db) as c:return c.execute('select id,rel_path from chapters order by id').fetchall()
   original=rows();self.assertEqual(len(original),40)
   sources={str(p.relative_to(dst)):hashlib.sha256(p.read_bytes()).hexdigest() for p in (dst/'原书入库').rglob('*') if p.is_file()}
   first=next((dst/'原书入库').rglob('*.epub'));shutil.copyfile(first,dst/'原书入库/duplicate.epub')
   self.run_script(dst/'_系统/library.py','sync');self.assertEqual(rows(),original)
   state=dst/'_系统/reading_state.json';state.write_text('{"test":"keep"}')
   note=dst/'笔记卡片/note.md';note.write_text('独立测试笔记')
   config=dst/'_系统/metadata_overrides.json';before=config.read_bytes()
   self.run_script(SKILL/'scripts/init_library.py',dst,'--upgrade')
   self.assertEqual(state.read_text(),'{"test":"keep"}');self.assertEqual(note.read_text(),'独立测试笔记');self.assertEqual(config.read_bytes(),before);self.assertEqual(rows(),original)
   for p,h in sources.items():self.assertEqual(hashlib.sha256((dst/p).read_bytes()).hexdigest(),h)
 def test_empty_install(self):
  with tempfile.TemporaryDirectory() as td:
   dst=Path(td)/'empty';self.run_script(SKILL/'scripts/init_library.py',dst)
   with sqlite3.connect(dst/'_系统/私人图书馆.db') as c:self.assertEqual(c.execute('select count(*) from works').fetchone()[0],0)
if __name__=='__main__':unittest.main()
