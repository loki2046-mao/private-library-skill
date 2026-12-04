"""Local library operations. No network or model service required."""
import argparse,hashlib,json,os,shutil,sqlite3,subprocess,sys,time,urllib.request,webbrowser
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
SYS=ROOT/'_系统'
import file_lock

def digest(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
    return h.hexdigest()

def sync():
    import ingest_books as ingest,build_index
    inbox=ROOT/'原书入库';inbox.mkdir(exist_ok=True)
    with (SYS/'sync.lock').open('a+') as lock:
        file_lock.flock(lock,file_lock.LOCK_EX)
        known={}
        for p in (ROOT/'书稿库').glob('*/book.json'):
            m=json.loads(p.read_text());h=m.get('source_sha256')
            if h:known[h]=str(p.parent)
        report={'converted':[],'skipped':[],'duplicates':[],'errors':[]}
        for p in sorted(inbox.rglob('*')):
            if not p.is_file() or p.suffix.lower() not in ingest.SUPPORTED_EXTS or p.name.startswith('.'):continue
            if p.is_symlink() or not p.resolve().is_relative_to(inbox.resolve()):
                report['errors'].append({'file':str(p.relative_to(inbox)),'error':'外部软链接不会自动扫描，请复制授权文件到入库目录。'});continue
            try:
                if getattr(p.stat(),'st_flags',0)&0x40000000:raise ValueError('云端占位：请先下载到本机。')
                before=p.stat();h=digest(p)
                if h in known:
                    report['duplicates'].append(p.name);continue
                # Same source changing must not silently replace chapters and invalidate notes.
                existing=[]
                for mpath in (ROOT/'书稿库').glob('*/book.json'):
                    m=json.loads(mpath.read_text())
                    if m.get('source_file')==str(p.resolve()):existing.append(mpath)
                if existing:raise ValueError('已导入来源发生变化，请另存为新版本；旧章节与笔记保留。')
                data=ingest.ingest_single_book(p,category_hint=p.parent.relative_to(inbox).parts[0] if p.parent!=inbox else '')
                after=p.stat()
                if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):raise ValueError('导入期间文件仍在变化，请重新检查该书。')
                if data['status']=='converted':
                    meta=Path(data['out_dir'])/'book.json';m=json.loads(meta.read_text());m['source_sha256']=h;meta.write_text(json.dumps(m,ensure_ascii=False,indent=2));known[h]=data['out_dir']
                report['converted' if data['status']=='converted' else 'skipped'].append(p.name)
            except Exception as e:report['errors'].append({'file':p.name,'error':str(e)})
        build_index.sync_index(full_rebuild=False,quiet=True)
        for folder in ('正文目录补齐','书架体验升级','标题与正文修复'):(SYS/folder).mkdir(exist_ok=True)
        for name in ('build_reading_navigation.py','build_chapter_labels.py'):
            subprocess.run([sys.executable,str(SYS/name)],check=True,stdout=subprocess.DEVNULL)
        (SYS/'last-sync.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
        print(json.dumps({k:len(v) for k,v in report.items()},ensure_ascii=False))
        for e in report['errors']:print(e['file']+': '+e['error'],file=sys.stderr)
        return bool(report['errors'])

def health(port):
    try:
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f'http://127.0.0.1:{port}/api/health',timeout=.3) as response: data=json.load(response)
        return data if data.get('root')==str(ROOT) and data.get('service')=='loki-private-library' else None
    except Exception:return None

def start(no_browser=False):
    if not (SYS/'私人图书馆.db').exists():sync()
    running=next(((p,health(p)) for p in range(8765,8786) if health(p)),None)
    if running:
        port,data=running
        if data.get('mtime')!=round((SYS/'serve_library.py').stat().st_mtime,1):
            raise SystemExit('服务代码已更新。请关闭原服务后重开；不会终止未知进程。')
    else:
        import socket
        port=None
        for candidate in range(8765,8786):
            with socket.socket() as sock:
                try:sock.bind(('127.0.0.1',candidate));port=candidate;break
                except OSError:continue
        if port is None:raise SystemExit('8765–8785 端口均被占用。')
        with (SYS/'server.log').open('ab') as log:
            kwargs={'creationflags':subprocess.CREATE_NEW_PROCESS_GROUP} if os.name=='nt' else {'start_new_session':True}
            proc=subprocess.Popen([sys.executable,str(SYS/'serve_library.py'),'--port',str(port)],cwd=ROOT,stdout=log,stderr=log,**kwargs)
        for _ in range(50):
            if health(port):break
            if proc.poll() is not None:raise SystemExit('启动失败，请查看 _系统/server.log。')
            time.sleep(.2)
        else:raise SystemExit('服务未就绪，请查看日志。')
        (SYS/'server.json').write_text(json.dumps({'pid':proc.pid,'port':port}))
    url=f'http://127.0.0.1:{port}/';print(url)
    if not no_browser:webbrowser.open(url)

def main():
    parser=argparse.ArgumentParser();parser.add_argument('command',choices=['sync','start','watch','doctor']);parser.add_argument('--no-browser',action='store_true');parser.add_argument('--interval',type=int,default=30);a=parser.parse_args()
    if a.command=='start':start(a.no_browser)
    elif a.command=='sync':return sync()
    elif a.command=='doctor':
        con=sqlite3.connect(':memory:');con.execute('CREATE VIRTUAL TABLE test USING fts5(text)')
        print('Python',sys.version.split()[0],'; SQLite FTS5 OK; root:',ROOT)
        print('PDF 可选依赖：pypdf / PyMuPDF / pdftotext；Kindle: ebook-convert；OCR 需额外本地工具。')
    else:
        last=None
        print('监听已开始；Ctrl+C 停止。只处理原书入库，不删除来源。')
        while True:
            current=tuple((str(p),p.stat().st_size,p.stat().st_mtime_ns) for p in (ROOT/'原书入库').rglob('*') if p.is_file())
            if current!=last:
                time.sleep(2)
                stable=tuple((str(p),p.stat().st_size,p.stat().st_mtime_ns) for p in (ROOT/'原书入库').rglob('*') if p.is_file())
                if current==stable:sync();last=current
            time.sleep(max(5,a.interval))
    return 0
if __name__=='__main__':raise SystemExit(main())
