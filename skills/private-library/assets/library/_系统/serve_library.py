from contextlib import closing
import file_lock as fcntl
#!/usr/bin/env python3
"""私人图书馆本机服务：固定回环监听，只暴露专用接口与两个静态文件。"""
import argparse,ctypes,heapq,collections,datetime,json,os,re,sqlite3,subprocess,sys,tempfile,threading,time,uuid
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit,parse_qs,unquote,quote
import lib_search as search
from status_store import set_status
from chapter_labels import ChapterLabels
from body_corrections import BodyCorrections
from source_pages import SourcePages
ROOT=Path(__file__).resolve().parent.parent
STARTED_MTIME=round(os.path.getmtime(__file__),1)

class Library:
    def __init__(self,root):self.root=Path(root);self.system=self.root/'_系统';self.labels=ChapterLabels(self.root);self.corrections=BodyCorrections(self.root);self.source_pages=SourcePages(self.root)
    def db(self):
        c=sqlite3.connect((self.system/'私人图书馆.db').as_uri()+'?mode=ro',uri=True,timeout=20);c.row_factory=sqlite3.Row;return closing(c)
    def overrides(self):return json.loads((self.system/'metadata_overrides.json').read_text(encoding='utf-8'))
    def catalog(self):
        with self.db() as db:
            db.execute('BEGIN')
            works=[dict(r) for r in db.execute('SELECT * FROM works ORDER BY dir_name')]
            chapters=[list(r) for r in db.execute('SELECT id,work_id,chapter_num,title,char_count,excerpt,rel_path,file_mtime FROM chapters ORDER BY work_id,chapter_num,id')]
            chunks=db.execute('SELECT COUNT(*) FROM chunks').fetchone()[0]
        labels=self.labels.entries()
        for row in chapters:row[3]=self.labels.title(labels,row[0],row[3],row[6])
        shelf=self.read_shelf()
        ov=self.overrides();statuses=ov.get('read_status_map',{});authors=collections.defaultdict(list);cats=collections.defaultdict(list)
        for w in works:
            w['want_to_read']=bool(shelf.get(str(w['id']),False));w['read_status']=statuses.get(w['dir_name'],statuses.get(w['title'],'未读'));authors[w['author']].append(w);cats[w['category']].append(w)
        def summary(name,ws):return {'name':name,'book_count':len(ws),'work_count':len(ws),'chapter_count':sum(w['chapter_count'] for w in ws),'total_chars':sum(w['total_chars'] for w in ws)}
        return {'live_from_db':True,'works':works,'chapters':chapters,'authors':sorted([summary(n,ws) for n,ws in authors.items()],key=lambda a:(-a['book_count'],a['name'])),'categories':[{**summary(n,cats[n]),'use_case':ov.get('category_use_cases',{}).get(n,'')} for n in dict.fromkeys(ov.get('categories',[])+list(cats))],'notes_index':[], 'generated_at':datetime.datetime.now().isoformat(),'stats':{'total_works':len(works),'total_chapters':len(chapters),'total_chunks':chunks,'total_authors':len(authors),'total_chars':sum(w['total_chars'] for w in works)}}
    def chapter(self,q):
        with self.db() as db:
            if q.get('id'):r=db.execute('SELECT rel_path FROM chapters WHERE id=?',(int(q['id']),)).fetchone()
            else:r=db.execute('SELECT rel_path FROM chapters WHERE rel_path=?',(q.get('rel',''),)).fetchone()
        if not r:raise FileNotFoundError('章节不存在')
        root=(self.root/'书稿库').resolve();p=(root/r[0]).resolve()
        if not p.is_relative_to(root) or p.suffix!='.md':raise PermissionError('章节路径越界')
        return self.corrections.corrected(r[0],p.read_text(encoding='utf-8'))
    def search(self,q):
        raw=q.get('q','').strip()
        if len(raw)>500:raise ValueError('搜索词过长')
        limit=max(1,min(100,int(q.get('limit','40'))));fq,terms,expanded=search.build_fts_query(raw,expand=q.get('expand')=='1')
        if not fq:return [],[]
        sql='''SELECT c.chapter_id AS id,c.work_id,c.chunk_idx,c.char_start,c.text_z,ch.work_dir,ch.work_title,ch.author,ch.category,ch.source_format,ch.title,ch.char_count,ch.rel_path,w.read_status,bm25(chunks_fts) AS score FROM chunks_fts JOIN chunks c ON c.id=chunks_fts.rowid JOIN chapters ch ON ch.id=c.chapter_id JOIN works w ON w.id=c.work_id WHERE chunks_fts MATCH ?'''
        args=[fq];statuses=self.overrides().get('read_status_map',{})
        with self.db() as db:
            effective={r['id']:statuses.get(r['dir_name'],statuses.get(r['title'],'未读')) for r in db.execute('SELECT id,dir_name,title FROM works')}
        if q.get('status'):
            ids=[wid for wid,status in effective.items() if status==q['status']]
            if not ids:return [],expanded
            sql+=' AND c.work_id IN ('+','.join('?' for _ in ids)+')';args.extend(ids)
        if q.get('work_id'):
            sql+=' AND c.work_id=?';args.append(int(q['work_id']))
        for key,column in [('author','ch.author'),('category','ch.category'),('work_dir','ch.work_dir')]:
            if q.get(key):sql+=' AND '+column+'=?';args.append(q[key])
        # 排名后按章节/书/段落去重，先查询全部命中，避免前几十个段落挤掉其他书。
        ub=q.get('unique_by','chapter');labels=self.labels.entries()
        sql+=' ORDER BY score';picked=[];seen=set()
        with self.db() as db:
            active=self.corrections.active(db);patched={ch['id'] for ch,_ in active}
            corrected=self.corrections.search_rows(active,fq)
            def allowed(r):
                if q.get('status') and effective.get(r['work_id'])!=q['status']:return False
                if q.get('work_id') and r['work_id']!=int(q['work_id']):return False
                return all(not q.get(k) or r[k]==q[k] for k in ('author','category','work_dir'))
            rows=heapq.merge((dict(r) for r in db.execute(sql,args) if r['id'] not in patched),(r for r in corrected if allowed(r)),key=lambda r:r['score'])
            for row in rows:
                if ub=='work':key=row['work_dir']
                elif ub=='chunk':key=(row['id'],row['chunk_idx'])
                else:key=row['id']
                if key in seen:continue
                seen.add(key);r=dict(row);r['title']=self.labels.title(labels,r['id'],r['title'],r['rel_path']);r['read_status']=effective.get(r['work_id'],'未读');text=r.pop('corrected_text') if 'corrected_text' in r else search.decompress_text(r.pop('text_z'));r['snippet']=search.extract_dense_snippet(text,terms,window=175)
                lines=[ln.strip() for ln in text.splitlines() if ln.strip()]
                anchor=next((ln for ln in lines if any(t.lower() in ln.lower() for t in terms)), lines[0] if lines else '')
                r['anchor_text']=search.match_anchor(anchor,terms)
                picked.append(r)
                if len(picked)>=limit:break
        return picked,expanded
    def _atomic_json_write(self,path,data):
        fd,tmp=tempfile.mkstemp(prefix='.tmp-',dir=self.system)
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(data,f,ensure_ascii=False,indent=2);f.flush();os.fsync(f.fileno())
            os.replace(tmp,path)
        finally:
            if os.path.exists(tmp):os.unlink(tmp)
    def read_shelf(self):
        p=self.system/'reading_shelf.json'
        return json.loads(p.read_text()) if p.exists() else {}
    def save_shelf(self,data):
        wid=int(data.get('work_id',0));wanted=data.get('wanted')
        if not isinstance(wanted,bool):raise ValueError('想读状态无效')
        with self.db() as db:
            if not db.execute('SELECT 1 FROM works WHERE id=?',(wid,)).fetchone():raise ValueError('书目不存在')
        with (self.system/'reading_shelf.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            cur=self.read_shelf();cur[str(wid)]=wanted
            self._atomic_json_write(self.system/'reading_shelf.json',cur)
        return wanted
    def read_progress(self):
        p=self.system/'reading_state.json'
        if not p.exists():return {'version':1,'last_opened':None,'chapters':{},'read_chapters':{}}
        try:
            d=json.loads(p.read_text(encoding='utf-8'))
            if not isinstance(d,dict):raise ValueError()
        except Exception:return {'version':1,'last_opened':None,'chapters':{},'read_chapters':{}}
        return {'version':1,'last_opened':d.get('last_opened'),'chapters':d.get('chapters') if isinstance(d.get('chapters'),dict) else {},'read_chapters':d.get('read_chapters') if isinstance(d.get('read_chapters'),dict) else {}}
    def save_progress(self,data):
        p=self.system/'reading_state.json'
        with (self.system/'reading_state.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            cur=self.read_progress()
            inc_last=data.get('last_opened')
            if isinstance(inc_last,dict) and inc_last.get('chapter_id'):
                cur_ts=(cur.get('last_opened') or {}).get('updated_at',0) or 0
                inc_ts=int(inc_last.get('updated_at') or 0)
                if inc_ts>=cur_ts:
                    cur['last_opened']={'chapter_id':int(inc_last['chapter_id']),'work_id':int(inc_last.get('work_id') or 0),'work_dir':str(inc_last.get('work_dir') or '')[:200],'updated_at':inc_ts}
            inc_chaps=data.get('chapters')
            if isinstance(inc_chaps,dict):
                for cid,entry in inc_chaps.items():
                    if not isinstance(entry,dict):continue
                    cid_s=str(cid)[:32]
                    inc_ts=int(entry.get('updated_at') or entry.get('ts') or 0)
                    old=cur['chapters'].get(cid_s) or {}
                    old_ts=int(old.get('updated_at') or old.get('ts') or 0)
                    if inc_ts<old_ts:continue
                    clean={'work_id':int(entry.get('work_id') or old.get('work_id') or 0),'work_dir':str(entry.get('work_dir') or old.get('work_dir') or '')[:200],'pct':max(0,min(100,int(entry.get('pct') or 0))),'anchor_text':str(entry.get('anchor_text') or '')[:160],'anchor_offset':max(0.0,min(1.0,float(entry.get('anchor_offset') or 0.0))),'updated_at':inc_ts}
                    cur['chapters'][cid_s]=clean
            inc_reads=data.get('read_chapters')
            if isinstance(inc_reads,dict):
                for cid,entry in inc_reads.items():
                    if not isinstance(entry,dict):continue
                    cid_s=str(cid)[:32]
                    inc_ts=int(entry.get('ts') or 0)
                    old_ts=int((cur['read_chapters'].get(cid_s) or {}).get('ts') or 0)
                    if inc_ts>=old_ts:cur['read_chapters'][cid_s]={'ts':inc_ts,'read':entry.get('read') is not False}
            rem_reads=data.get('remove_read_chapters')
            if isinstance(rem_reads,list):
                for cid in rem_reads:cur['read_chapters'].pop(str(cid),None)
            self._atomic_json_write(p,cur)
            return cur
    def read_draft(self):
        p=self.system/'note_draft.json'
        if not p.exists():return {}
        try:
            d=json.loads(p.read_text(encoding='utf-8'))
            return d if isinstance(d,dict) else {}
        except Exception:return {}
    def save_draft(self,data):
        p=self.system/'note_draft.json'
        with (self.system/'note_draft.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            cur=self.read_draft()
            if data.get('clear'):
                data={'updated_at':data.get('updated_at') or max(int(time.time()*1000),int(cur.get('updated_at') or 0)+1)}
            inc_ts=int(data.get('updated_at') or 0)
            old_ts=int(cur.get('updated_at') or 0)
            if inc_ts<old_ts:return cur
            draft={'title':str(data.get('title') or '')[:200],'quote':str(data.get('quote') or '')[:200000],'thought':str(data.get('thought') or '')[:200000],'note_dir':str(data.get('note_dir') or '仅个人滋养')[:60],'source':data.get('source') if isinstance(data.get('source'),dict) else None,'sources':data.get('sources')[:40] if isinstance(data.get('sources'),list) else [],'updated_at':inc_ts}
            self._atomic_json_write(p,draft)
            return draft
    def notes(self):
        root=self.root/'笔记卡片';root.mkdir(exist_ok=True);out=[]
        for p in sorted(root.glob('*.md'),key=lambda f:f.stat().st_mtime,reverse=True):
            if p.is_symlink():continue
            content=p.read_text(encoding='utf-8');title=next((s[2:] for s in content.splitlines() if s.startswith('# ')),p.stem)
            out.append({'filename':p.name,'title':title,'mtime':datetime.datetime.fromtimestamp(p.stat().st_mtime).date().isoformat(),'content':content,'source':'disk'})
        return out
    def save_note(self,data):
        content=data.get('content');name=data.get('filename') or data.get('title') or '精读笔记'
        if not isinstance(content,str) or len(content)>500000:raise ValueError('笔记内容为空或过长')
        if not isinstance(name,str):raise ValueError('笔记名称无效')
        name=re.sub(r'[\\/:*?"<>|\x00-\x1f]','-',name).strip('. ')[:100] or '精读笔记'
        root=self.root/'笔记卡片';root.mkdir(exist_ok=True)
        for _ in range(5):
            p=root/(name+'-'+uuid.uuid4().hex[:10]+'.md')
            try:
                with p.open('x',encoding='utf-8') as f:f.write(content)
                return str(p.relative_to(self.root))
            except FileExistsError:continue
        raise RuntimeError('笔记文件名冲突，请重试')
    def define(self,q):
        term=str(q.get('term','') or '').strip()
        if not term or len(term)>120:raise ValueError('词条长度不合法')
        definition=''
        if sys.platform=='darwin':
            try:
                cs=ctypes.CDLL('/System/Library/Frameworks/CoreServices.framework/CoreServices')
                cf=ctypes.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
                cf.CFStringCreateWithCString.argtypes=[ctypes.c_void_p,ctypes.c_char_p,ctypes.c_uint32]
                cf.CFStringCreateWithCString.restype=ctypes.c_void_p
                cf.CFStringGetLength.argtypes=[ctypes.c_void_p];cf.CFStringGetLength.restype=ctypes.c_long
                cf.CFStringGetCString.argtypes=[ctypes.c_void_p,ctypes.c_char_p,ctypes.c_long,ctypes.c_uint32];cf.CFStringGetCString.restype=ctypes.c_bool
                cf.CFRelease.argtypes=[ctypes.c_void_p]
                class _CFRange(ctypes.Structure):_fields_=[('location',ctypes.c_long),('length',ctypes.c_long)]
                cs.DCSCopyTextDefinition.argtypes=[ctypes.c_void_p,ctypes.c_void_p,_CFRange];cs.DCSCopyTextDefinition.restype=ctypes.c_void_p
                s=cf.CFStringCreateWithCString(None,term.encode('utf-8'),0x08000100)
                if s:
                    res=cs.DCSCopyTextDefinition(None,s,_CFRange(0,cf.CFStringGetLength(s)))
                    cf.CFRelease(s)
                    if res:
                        buf=ctypes.create_string_buffer(32768)
                        if cf.CFStringGetCString(res,buf,len(buf),0x08000100):definition=buf.value.decode('utf-8','ignore').strip()
                        cf.CFRelease(res)
            except Exception:definition=''
        hits=[]
        try:
            rows,_=self.search({'q':term,'limit':'3','expand':'0','unique_by':'work'})
            hits=[{'id':r['id'],'work_title':r['work_title'],'author':r['author'],'title':r['title'],'snippet':r['snippet']} for r in rows]
        except Exception:hits=[]
        return {'term':term,'definition':definition,'hits':hits}
    def open_dict(self,data):
        term=re.sub(r'[\x00-\x1f]+',' ',str(data.get('term','') or '')).strip()[:120]
        if not term:raise ValueError('词条为空')
        if sys.platform!='darwin':raise ValueError('当前系统不支持 macOS 词典')
        subprocess.Popen(['open','dict://'+quote(term)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        return {'term':term}

class Handler(BaseHTTPRequestHandler):
    server_version='PrivateLibrary/1'
    def log_message(self,*args):pass
    def reply(self,status,data,kind='application/json; charset=utf-8'):
        body=json.dumps(data,ensure_ascii=False).encode() if not isinstance(data,bytes) else data
        self.send_response(status);self.send_header('Content-Type',kind);self.send_header('Content-Length',str(len(body)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer');self.send_header('Cross-Origin-Resource-Policy','same-origin');self.end_headers();self.wfile.write(body)
    def allowed(self,write=False):
        expected='127.0.0.1:'+str(self.server.server_port)
        if self.headers.get('Host')!=expected:raise PermissionError('仅允许本机地址')
        origin=self.headers.get('Origin')
        navigation=(not write and unquote(urlsplit(self.path).path) in ('/','/私人图书馆.html','/api/jump') and self.headers.get('Sec-Fetch-Dest')=='document')
        if (write and origin!='http://'+expected) or (origin and origin!='http://'+expected) or (self.headers.get('Sec-Fetch-Site')=='cross-site' and not navigation):raise PermissionError('仅允许同源请求')
    def do_GET(self):self.dispatch(False)
    def do_POST(self):self.dispatch(True)
    def do_OPTIONS(self):self.reply(403,{'ok':False,'error':'不允许跨域调用'})
    def dispatch(self,write):
        try:
            self.allowed(write);url=urlsplit(self.path);p=unquote(url.path);q={k:v[0] for k,v in parse_qs(url.query).items()};lib=self.server.library
            if write:
                if self.headers.get('Content-Type','').split(';')[0]!='application/json':raise ValueError('需要 JSON 请求')
                n=int(self.headers.get('Content-Length','0'))
                if not 0<n<=1048576:raise ValueError('请求大小不合法')
                data=json.loads(self.rfile.read(n))
                if not isinstance(data,dict):raise ValueError('请求格式错误')
                if p=='/api/status':set_status(lib.root,data.get('work_dir',''),data.get('status',''));result={}
                elif p=='/api/notes':result={'rel_path':lib.save_note(data)}
                elif p=='/api/progress':result={'state':lib.save_progress(data)}
                elif p=='/api/draft':result={'draft':lib.save_draft(data)}
                elif p=='/api/shelf':result={'wanted':lib.save_shelf(data)}
                elif p=='/api/open-dict':result=lib.open_dict(data)
                else:raise FileNotFoundError('接口不存在')
            elif p=='/api/health':result={'service':'loki-private-library','host':'127.0.0.1','port':self.server.server_port,'root':str(lib.root),'api_version':2,'mtime':STARTED_MTIME}
            elif p=='/api/catalog':result={'catalog':lib.catalog()}
            elif p=='/api/source-page':
                data=lib.source_pages.render(int(q.get('work_id','0')),int(q.get('page','0')));self.reply(200,data,'image/jpeg');return
            elif p=='/api/chapter':
                result={'content':lib.chapter(q)}
                with lib.db() as db:
                    ch=db.execute('SELECT work_id FROM chapters WHERE id=? OR rel_path=?',(int(q.get('id') or 0),q.get('rel',''))).fetchone()
                if ch:result['source_pages']=lib.source_pages.info(ch['work_id'])
            elif p=='/api/search':rows,expanded=lib.search(q);result={'results':rows,'expanded':expanded}
            elif p=='/api/define':result=lib.define(q)
            elif p=='/api/jump':
                site=q.get('site','');term=str(q.get('q','') or '').strip()[:400];enc=quote(term)
                targets={'gtrans':'https://translate.google.com/?sl=auto&tl=zh-CN&op=translate&text='+enc,'deepl':'https://www.deepl.com/translator#auto/zh/'+enc,'zdic':'https://www.zdic.net/hans/'+enc,'wiki':'https://zh.wikipedia.org/wiki/Special:Search?search='+enc,'ai':'https://gemini.google.com/app'}
                dest=targets.get(site)
                if not dest:raise ValueError('未知跳转目标')
                self.send_response(302);self.send_header('Location',dest);self.send_header('Cache-Control','no-store');self.end_headers();return
            elif p=='/api/notes':result={'notes':lib.notes()}
            elif p=='/api/progress':result={'state':lib.read_progress()}
            elif p=='/api/draft':result={'draft':lib.read_draft()}
            elif p in ('/','/私人图书馆.html','/_系统/catalog-data.js','/_系统/reading-navigation.js','/_系统/chapter-labels.js'):
                f=lib.root/(p.lstrip('/') if p.endswith('.js') else '私人图书馆.html');self.reply(200,f.read_bytes(),'application/javascript; charset=utf-8' if p.endswith('.js') else 'text/html; charset=utf-8');return
            else:raise FileNotFoundError('资源不存在')
            self.reply(200,{'ok':True,**result})
        except PermissionError as e:self.reply(403,{'ok':False,'error':str(e)})
        except FileNotFoundError as e:self.reply(404,{'ok':False,'error':str(e)})
        except (ValueError,TypeError,sqlite3.OperationalError) as e:self.reply(400,{'ok':False,'error':str(e)})
        except Exception:self.reply(500,{'ok':False,'error':'本地服务处理失败，请检查日志与数据文件'})

def make_server(root=ROOT,port=8765):
    server=ThreadingHTTPServer(('127.0.0.1',port),Handler);server.library=Library(root);server.daemon_threads=True;return server

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--port',type=int,default=8765);args=parser.parse_args()
    server=make_server(port=args.port);print(f'私人图书馆：http://127.0.0.1:{server.server_port}/',flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()
if __name__=='__main__':main()
