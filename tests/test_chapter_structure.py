import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"skills/private-library/assets/library/_系统"))
import unittest
from chapter_structure import split_epub_html,split_pdf_pages,compact

class ChapterStructureTests(unittest.TestCase):
    def test_epub_anchor_order_is_body_order_not_toc_order(self):
        raw='<html><body><h1 id="a">第一章</h1><p>甲正文。</p><h1 id="b">第二章</h1><p>乙正文。</p></body></html>'
        r=split_epub_html(raw,[('b','第二章'),('a','第一章')],'卷首')
        self.assertEqual([t for t,_ in r],['第一章','第二章'])
        self.assertIn('甲正文',r[0][1]);self.assertIn('乙正文',r[1][1])
    def test_short_chapter_is_not_discarded(self):
        r=split_epub_html('<p id="poem">月落。</p><p id="end">完。</p>',[('poem','短诗'),('end','尾声')],'卷首')
        self.assertEqual(len(r),2)
    def test_pdf_toc_and_stale_offsets_do_not_reorder_body(self):
        pages=['目录\n第一章 起点\n第二章 转折\n第三章 终点\n尾声', '新版前言\n'+'前言内容。'*50,'第一章\n起点\n'+'甲正文。'*80,'第二章 转折\n'+'乙正文。'*80,'第三章 终点\n'+'丙正文。'*80,'尾声\n结束。']
        toc=[[1,'第一章 起点',6],[1,'第二章 转折',1],[1,'第三章 终点',2],[1,'尾声',3]]
        chapters,info=split_pdf_pages('unused',pages,toc)
        self.assertEqual([t for t,_ in chapters],['卷首','第一章 起点','第二章 转折','第三章 终点','尾声'])
        self.assertEqual(compact(''.join(b for _,b in chapters)),compact(''.join(pages)))
        self.assertEqual(info['toc_pages_skipped'],[1])
    def test_no_outline_preserves_pages_without_inventing_chapters(self):
        chapters,info=split_pdf_pages('unused',['甲内容','','乙内容'],[])
        self.assertEqual([t for t,_ in chapters],['第 1 页','第 3 页'])
        self.assertEqual(info['method'],'physical_pages')
    def test_two_sections_on_same_page(self):
        p=['第一章 起点\n'+'甲正文'*100+'\n第二章 转折\n'+'乙正文'*100]
        r,_=split_pdf_pages('unused',p,[[1,'第一章 起点',1],[1,'第二章 转折',1]])
        self.assertEqual(len(r),2);self.assertIn('乙正文',r[1][1])
if __name__=='__main__':unittest.main()
