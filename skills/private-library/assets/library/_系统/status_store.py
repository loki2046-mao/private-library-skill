import file_lock as fcntl
"""CLI 与本地服务共用阅读状态保存；元数据为持久来源。"""
import json,sqlite3,os,tempfile
from pathlib import Path

def set_status(root, book, status):
    if status not in ('未读','在读','读完'):raise ValueError('不支持的阅读状态')
    system=Path(root)/'_系统';path=system/'metadata_overrides.json'
    with (system/'metadata_overrides.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        with sqlite3.connect(system/'私人图书馆.db',timeout=.2) as db:
            matches=db.execute('SELECT dir_name FROM works WHERE dir_name=?',(book,)).fetchall()
            if not matches:matches=db.execute('SELECT dir_name FROM works WHERE title=?',(book,)).fetchall()
            if len(matches)!=1:raise ValueError('书目不存在或同名版本不唯一，请指定目录名')
            key=matches[0][0];data=json.loads(path.read_text(encoding='utf-8'));data.setdefault('read_status_map',{})[key]=status
            fd,tmp=tempfile.mkstemp(prefix='.status-',dir=system)
            try:
                with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(data,f,ensure_ascii=False,indent=2);f.flush();os.fsync(f.fileno())
                os.replace(tmp,path)
            finally:
                if os.path.exists(tmp):os.unlink(tmp)
            try:db.execute('UPDATE works SET read_status=? WHERE dir_name=?',(status,key))
            except sqlite3.OperationalError:pass # JSON 已持久保存；索引状态是可重建派生值。
    return key
