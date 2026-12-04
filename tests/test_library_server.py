import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"skills/private-library/assets/library/_系统"))
import json,sqlite3,tempfile,threading,unittest,urllib.request,urllib.error
from pathlib import Path
import build_index as index
from serve_library import make_server,Library
from status_store import set_status

class ServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.root=Path(cls.tmp.name);system=cls.root/'_系统';system.mkdir();(cls.root/'笔记卡片').mkdir();(cls.root/'私人图书馆.html').write_text('fixture');(system/'catalog-data.js').write_text('window.LIBRARY_CATALOG={};')
        (system/'metadata_overrides.json').write_text(json.dumps({'categories':['科学'],'manual_field':{'keep':True},'read_status_map':{}},ensure_ascii=False))
        with sqlite3.connect(system/'私人图书馆.db') as db:
            index.init_schema(db)
            for i in (1,2):
                d='版本'+str(i);(cls.root/'书稿库'/d).mkdir(parents=True);(cls.root/'书稿库'/d/'一.md').write_text('只有正文才有的量子纠缠论述')
                db.execute('INSERT INTO works(id,dir_name,title,author,category,chapter_count,total_chars) VALUES(?,?,?,?,?,1,20)',(i,d,'同名书','作者','科学'))
                db.execute('INSERT INTO chapters(id,work_id,work_dir,work_title,author,category,title,rel_path,char_count) VALUES(?,?,?,?,?,?,?,?,20)',(i,i,d,'同名书','作者','科学','没有关键词的章名',d+'/一.md'))
                index.insert_chapter_chunks(db.cursor(),i,i,'只有正文才有的量子纠缠论述')
        cls.s=make_server(cls.root,0);cls.thread=threading.Thread(target=cls.s.serve_forever,daemon=True);cls.thread.start();cls.url=f'http://127.0.0.1:{cls.s.server_port}'
    @classmethod
    def tearDownClass(cls):cls.s.shutdown();cls.s.server_close();cls.tmp.cleanup()
    def request(self,path,data=None,headers=None):
        h={'Content-Type':'application/json','Origin':self.url};h.update(headers or {})
        req=urllib.request.Request(self.url+path,data=json.dumps(data).encode() if data is not None else None,headers=h)
        try:
            with urllib.request.urlopen(req) as r:return r.status,json.load(r)
        except urllib.error.HTTPError as e:
            with e:return e.code,json.load(e)
    def test_wanted_shelf_persistence_and_isolation(self):
        before=(self.root/'_系统/metadata_overrides.json').read_bytes()
        self.assertEqual(self.request('/api/shelf',{'work_id':1,'wanted':True})[1]['wanted'],True)
        ws=Library(self.root).catalog()['works']
        self.assertTrue(ws[0]['want_to_read']);self.assertFalse(ws[1]['want_to_read'])
        self.assertEqual((self.root/'_系统/metadata_overrides.json').read_bytes(),before)
        self.assertEqual(self.request('/api/shelf',{'work_id':999,'wanted':True})[0],400)
        self.assertEqual(self.request('/api/shelf',{'work_id':1,'wanted':'yes'})[0],400)
        self.assertEqual(self.request('/api/shelf',{'work_id':1,'wanted':False})[1]['wanted'],False)

    def test_catalog_and_chapter(self):
        code,j=self.request('/api/catalog');self.assertEqual(code,200);self.assertEqual(j['catalog']['stats']['total_works'],2)
        self.assertIn('量子纠缠',self.request('/api/chapter?id=1')[1]['content'])
    def test_true_body_search_and_work_dedup(self):
        from urllib.parse import urlencode
        _,j=self.request('/api/search?'+urlencode({'q':'量子纠缠','unique_by':'work'}));self.assertEqual(len(j['results']),2);self.assertIn('量子纠缠',j['results'][0]['snippet'])
        self.assertEqual(self.request('/api/search?q=no_such_word')[1]['results'],[])
    def test_status_persist_and_filters(self):
        code,_=self.request('/api/status',{'work_dir':'版本1','status':'在读'});self.assertEqual(code,200)
        state=json.loads((self.root/'_系统/metadata_overrides.json').read_text());self.assertTrue(state['manual_field']['keep']);self.assertEqual(state['read_status_map']['版本1'],'在读')
        # New Library instance simulates restart; same source used by CLI.
        self.assertEqual(Library(self.root).catalog()['works'][0]['read_status'],'在读')
        set_status(self.root,'版本1','读完');self.assertEqual(self.request('/api/catalog')[1]['catalog']['works'][0]['read_status'],'读完')
        self.assertEqual(self.request('/api/status',{'work_dir':'同名书','status':'在读'})[0],400)
    def test_host_and_origin_boundaries(self):
        self.assertEqual(self.request('/api/catalog',headers={'Host':'evil.example'})[0],403)
        self.assertEqual(self.request('/api/status',{'work_dir':'版本1','status':'在读'},headers={'Origin':'https://evil.example'})[0],403)
        self.assertEqual(self.s.server_address[0],'127.0.0.1')
    def test_traversal_and_nonpublic_files(self):
        for path in ('/../README.md','/_系统/metadata_overrides.json','/api/chapter?rel=../../README.md','/原书入库/book.epub'):
            from urllib.parse import quote
            self.assertEqual(self.request(quote(path,safe='/?=.%'))[0],404)
    def test_notes_no_overwrite_or_traversal(self):
        payload={'filename':'../../escape','content':'# 测试笔记\n我的思考'}
        a=self.request('/api/notes',payload)[1]['rel_path'];b=self.request('/api/notes',payload)[1]['rel_path'];self.assertNotEqual(a,b)
        for p in (a,b):self.assertTrue((self.root/p).resolve().is_relative_to((self.root/'笔记卡片').resolve()))
        self.assertEqual(len(self.request('/api/notes')[1]['notes']),2)
    def test_missing_and_invalid_status(self):
        self.assertEqual(self.request('/api/chapter?id=9999')[0],404)
        self.assertEqual(self.request('/api/status',{'work_dir':'版本1','status':'invalid'})[0],400)

    def test_symbol_queries_are_literal(self):
        from urllib.parse import urlencode
        for q in ('AI-Agent','C++','foo:bar','NOT','OR','"'):
            self.assertEqual(self.request('/api/search?'+urlencode({'q':q}))[0],200,q)

    def test_index_writer_does_not_lose_status(self):
        from urllib.parse import urlencode
        db=sqlite3.connect(self.root/'_系统/私人图书馆.db')
        try:
            db.execute('BEGIN IMMEDIATE')
            self.assertEqual(self.request('/api/status',{'work_dir':'版本2','status':'在读'})[0],200)
            _,r=self.request('/api/search?'+urlencode({'q':'量子纠缠','status':'在读'}))
            self.assertTrue(any(x['work_dir']=='版本2' and x['read_status']=='在读' for x in r['results']))
        finally:db.rollback();db.close()

    def test_progress_merge_and_conflict_resolution(self):
        code,j=self.request('/api/progress',{'last_opened':{'chapter_id':1,'work_id':1,'work_dir':'版本1','updated_at':2000},'chapters':{'1':{'work_id':1,'work_dir':'版本1','pct':45,'anchor_text':'只有正文才有的量子纠缠论述','anchor_offset':0.2,'updated_at':2000}},'read_chapters':{'1':{'ts':2000}}})
        self.assertEqual(code,200);self.assertEqual(j['state']['last_opened']['chapter_id'],1)
        # Older timestamp must not overwrite newer progress
        code,j=self.request('/api/progress',{'last_opened':{'chapter_id':2,'work_id':2,'work_dir':'版本2','updated_at':1000},'chapters':{'1':{'work_id':1,'pct':10,'anchor_text':'旧位置','updated_at':1000}}})
        self.assertEqual(code,200);self.assertEqual(j['state']['last_opened']['chapter_id'],1);self.assertEqual(j['state']['chapters']['1']['pct'],45)
        # Explicit remove_read_chapters works without dropping reading position
        code,j=self.request('/api/progress',{'remove_read_chapters':['1']})
        self.assertEqual(code,200);self.assertNotIn('1',j['state']['read_chapters']);self.assertEqual(j['state']['chapters']['1']['pct'],45)
        self.assertEqual(self.request('/api/progress')[1]['state']['chapters']['1']['anchor_text'],'只有正文才有的量子纠缠论述')

    def test_draft_autosave_and_clear(self):
        code,j=self.request('/api/draft',{'title':'草稿A','quote':'引文','thought':'感想','source':{'chapter_id':1,'work_title':'同名书'},'sources':[{'chapter_id':1}],'updated_at':3000})
        self.assertEqual(code,200);self.assertEqual(j['draft']['title'],'草稿A')
        # Stale draft update ignored
        _,j2=self.request('/api/draft',{'title':'旧草稿','updated_at':1000})
        self.assertEqual(j2['draft']['title'],'草稿A')
        # Clear draft after formal save
        _,j3=self.request('/api/draft',{'clear':True})
        self.assertFalse(j3['draft']['quote']);self.assertFalse(j3['draft']['source'])
        _,late=self.request('/api/draft',{'thought':'延迟旧草稿','updated_at':3000})
        self.assertFalse(late['draft']['thought'])
        self.assertGreater(late['draft']['updated_at'],3000)

    def test_unread_tombstone_rejects_older_read(self):
        _,j=self.request('/api/progress',{'read_chapters':{'999':{'ts':6000,'read':False}}})
        self.assertFalse(j['state']['read_chapters']['999']['read'])
        _,j=self.request('/api/progress',{'read_chapters':{'999':{'ts':5000}}})
        self.assertFalse(j['state']['read_chapters']['999']['read'])

    def test_in_book_chunk_search_and_anchor(self):
        from urllib.parse import urlencode
        code,j=self.request('/api/search?'+urlencode({'q':'量子纠缠','work_id':'1','unique_by':'chunk'}))
        self.assertEqual(code,200);self.assertEqual(len(j['results']),1)
        self.assertEqual(j['results'][0]['work_id'],1)
        self.assertIn('char_start',j['results'][0])
        self.assertIn('量子纠缠',j['results'][0]['anchor_text'])

if __name__=='__main__':unittest.main()
