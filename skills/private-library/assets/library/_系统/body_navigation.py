"""Apply reviewed body evidence only while IDs, titles and manuscripts still match."""
import hashlib,json

def apply_reviewed(root,result):
    path=root/'_系统/body-navigation-overrides.json'
    if not path.exists():return []
    report=[]
    for wid,review in json.loads(path.read_text())['works'].items():
        nav=result['works'].get(wid)
        if nav is None or nav['mode']!='sections':
            report.append({'id':wid,'status':'skipped_existing_or_missing'});continue
        import sqlite3
        with sqlite3.connect((root/'_系统/私人图书馆.db').as_uri()+'?mode=ro',uri=True) as db:
            rows=list(db.execute('select id,title,rel_path from chapters where work_id=? order by chapter_num,id',(int(wid),)))
        snapshot=review['snapshot']
        if rows!=[(x['id'],x['title'],x['rel_path']) for x in snapshot]:
            report.append({'id':wid,'status':'stale_index'});continue
        if any(hashlib.sha256((root/'书稿库'/x['rel_path']).read_bytes()).hexdigest()!=x['sha256'] for x in snapshot):
            report.append({'id':wid,'status':'stale_body'});continue
        # Every parent must still be an open ancestor. This also prohibits cycles,
        # unknown IDs and crossing spans that would reorder physical content.
        active=[];parents=review['parents'];valid=True;ids={str(x[0]) for x in rows}
        if set(parents)-ids:valid=False
        for cid,_,_ in rows:
            par=parents.get(str(cid))
            if par is None:active=[]
            elif par not in active:valid=False;break
            else:active=active[:active.index(par)+1]
            active.append(cid)
        if not valid:
            report.append({'id':wid,'status':'invalid_spans'});continue
        nav.update(parents=parents,mode='hierarchy',basis='body_verified')
        report.append({'id':wid,'title':review['title'],'status':'applied','links':len(parents)})
    return report
