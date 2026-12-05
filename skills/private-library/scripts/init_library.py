#!/usr/bin/env python3
"""Install a standalone library; upgrades preserve all user data and settings."""
import argparse,re,json,shutil,subprocess,sys,time
from pathlib import Path
SKILL=Path(__file__).resolve().parents[1]
def main():
    parser=argparse.ArgumentParser();parser.add_argument('destination',type=Path);parser.add_argument('--demo',action='store_true');parser.add_argument('--upgrade',action='store_true');a=parser.parse_args()
    root=a.destination.expanduser().resolve();source=SKILL/'assets/library'
    if root==SKILL or SKILL.is_relative_to(root) or root.is_relative_to(SKILL):raise SystemExit('Choose a library folder outside the Skill package.')
    marker=root/'.private-library.json'
    if root.exists() and any(root.iterdir()) and not (a.upgrade and marker.is_file()):raise SystemExit('目标非空；已有本工具书库请加 --upgrade，其余请选择空目录。')
    root.mkdir(parents=True,exist_ok=True)
    backup=root/'_升级备份'/time.strftime('%Y%m%d-%H%M%S')
    for p in source.rglob('*'):
        if not p.is_file() or '__pycache__' in p.parts:continue
        rel=p.relative_to(source);dest=root/rel
        if dest.exists() and p.name=='metadata_overrides.json':continue
        if dest.exists() and dest.read_bytes()!=p.read_bytes():
            saved=backup/rel;saved.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(dest,saved)
        dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,dest)
    for name in ['原书入库','书稿库','笔记卡片']:(root/name).mkdir(exist_ok=True)
    marker.write_text(json.dumps({'application':'private-library','version':'1.1.0'},indent=2))
    if a.demo:
        demo_meta=json.loads((SKILL/'assets/demo-books/manifest.json').read_text())
        for p in (SKILL/'assets/demo-books').iterdir():
            if p.suffix.lower() in ('.epub','.txt','.pdf'):
                dest=root/'原书入库'/demo_meta[p.name]['category']/re.sub(r'^\d+-','',p.name)
                dest.parent.mkdir(exist_ok=True)
                if not dest.exists():shutil.copy2(p,dest)
    python=sys.executable
    (root/'打开图书馆.command').write_text('#!/bin/sh\ncd "$(dirname "$0")"\nexec '+"'"+python.replace("'","'\"'\"'")+"'"+' _系统/library.py start\n')
    (root/'同步新书.command').write_text('#!/bin/sh\ncd "$(dirname "$0")"\nexec '+"'"+python.replace("'","'\"'\"'")+"'"+' _系统/library.py sync\n')
    for n in ['打开图书馆.command','同步新书.command']:(root/n).chmod(0o755)
    (root/'打开图书馆.bat').write_text('@echo off\r\ncd /d "%~dp0"\r\n"'+python+'" _系统\\library.py start\r\npause\r\n')
    subprocess.run([python,str(root/'_系统/library.py'),'doctor'],check=True)
    subprocess.run([python,str(root/'_系统/library.py'),'sync'],check=True)
    print('完成。启动：',python,root/'_系统/library.py','start')
if __name__=='__main__':main()
