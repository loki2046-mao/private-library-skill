import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"skills/private-library/assets/library/_系统"))
import json,os,sqlite3,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import build_index as index
from metadata_quality import clean_metadata,recover_metadata,split_document_bundle,pdf_text_issue

class MetadataTests(unittest.TestCase):
    def test_pdf_quality(self):
        self.assertIn('质量不足',pdf_text_issue(['、飞']*40))
        self.assertIn('乱码',pdf_text_issue(['\u0378\x02正常文字'*100]))
        self.assertEqual(pdf_text_issue(['正常正文内容。'*100]*20),'')
        self.assertEqual(pdf_text_issue(['一页简短的有效文件']),'')
    def test_document_bundle(self):
        body='说明\n\n'+'\n\n'.join(f'File: skills\\part{i}\\SKILL.md\n正文{i}' for i in range(3))
        result=split_document_bundle([('Page',body)])
        self.assertEqual(len(result),4)
        self.assertEqual(result[1][0],'skills/part0/SKILL.md')
    def test_cleanup(self):
        self.assertEqual(clean_metadata('约翰&#183;马托尼\x00'),'约翰·马托尼')
    def test_explicit_frontmatter(self):
        self.assertEqual(recover_metadata('Aspose','Unknown',[('版权','书名：真实书名\n作者：真实作者')]),('真实书名','真实作者'))
    def test_dont_invent_author(self):
        self.assertEqual(recover_metadata('书','Unknown',[('正文','有人谈到作者鲁迅的作品。')])[1],'作者未识别')
    def test_override_survives_sync_and_search(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);system=root/'_系统';system.mkdir();corpus=root/'书稿库';folder=corpus/'原目录';folder.mkdir(parents=True)
            settings={'SYS_DIR':system,'LIB_ROOT':root,'CORPUS_DIR':corpus,'NOTES_DIR':root/'笔记卡片','DB_PATH':system/'test.db','OVERRIDES_PATH':system/'metadata_overrides.json','CATALOG_JS_PATH':system/'catalog-data.js','CATALOG_MD_PATH':root/'书目.md','SYNC_LOG_PATH':system/'log.md'}
            ov={'categories':['文学'],'exact_category_map':{'原目录':'文学'},'read_status_map':{'原目录':'在读'}}
            settings['OVERRIDES_PATH'].write_text(json.dumps(ov))
            (folder/'book.json').write_text(json.dumps({'title':'旧书名','author':'待补'}))
            (folder/'001.md').write_text('# 一\n\n- 书名：《旧书名》\n- 作者：待补\n- 章节序号：1\n\n正文保持原样。')
            with patch.multiple(index,**settings):
                index.sync_index(quiet=True)
                with sqlite3.connect(settings['DB_PATH']) as db:original=db.execute('select id from chapters').fetchone()[0]
                ov.update(exact_title_map={'原目录':'真实书名'},exact_author_map={'原目录':'真实作者'})
                settings['OVERRIDES_PATH'].write_text(json.dumps(ov));st=settings['OVERRIDES_PATH'].stat();os.utime(settings['OVERRIDES_PATH'],(st.st_atime,st.st_mtime+2))
                index.sync_index(quiet=True)
                with sqlite3.connect(settings['DB_PATH']) as db:
                    self.assertEqual(db.execute('select title,author,read_status from works').fetchone(),('真实书名','真实作者','在读'))
                    self.assertEqual(db.execute('select id,work_title,author from chapters').fetchone(),(original,'真实书名','真实作者'))
                    self.assertEqual(db.execute("select count(*) from chapters_fts where chapters_fts match ?",('"真 实 作 者"',)).fetchone()[0],1)
                    self.assertEqual(db.execute("select count(*) from chapters_fts where chapters_fts match ?",('"待 补"',)).fetchone()[0],0)
                self.assertEqual(index.sync_index(quiet=True),{'added':0,'updated':0,'removed':0})

if __name__=='__main__':unittest.main()
