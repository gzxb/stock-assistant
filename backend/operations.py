"""Local lifecycle controls and bounded daily SQLite backups."""
import asyncio
import os
import sqlite3
from datetime import datetime,timezone,timedelta
from pathlib import Path
from fastapi import Request

RUN_KEY=r'Software\Microsoft\Windows\CurrentVersion\Run'
RUN_NAME='StockAssistantLocal'

def startup(enabled=None):
    if os.name!='nt':return False
    import winreg
    command='powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "'+str(Path(__file__).resolve().parents[1]/'Start.ps1')+'" -NoBrowser'
    if enabled is not None:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER,RUN_KEY,0,winreg.KEY_SET_VALUE) as key:
            if enabled:winreg.SetValueEx(key,RUN_NAME,0,winreg.REG_SZ,command)
            else:
                try:winreg.DeleteValue(key,RUN_NAME)
                except FileNotFoundError:pass
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,RUN_KEY,0,winreg.KEY_READ) as key:
            return winreg.QueryValueEx(key,RUN_NAME)[0]==command
    except FileNotFoundError:return False

def backup(db,folder,day):
    folder=Path(folder).resolve();folder.mkdir(parents=True,exist_ok=True)
    target=folder/('auto-'+day+'.db')
    if not target.exists():
        pending=folder/('auto-'+day+'.pending')
        try:
            with db() as source:
                dest=sqlite3.connect(pending)
                try:
                    source.backup(dest)
                    if dest.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('备份校验失败')
                finally:dest.close()
            pending.replace(target)
        finally:
            if pending.exists():pending.unlink()
    for old in sorted(folder.glob('auto-????-??-??.db'),reverse=True)[14:]:
        if old.resolve().parent==folder:old.unlink()
    return target.name

def install(app,db,runtime):
    state=dict(last_backup=None,error=None);task=None
    async def loop():
        while True:
            try:
                day=datetime.now(timezone(timedelta(hours=8))).date().isoformat()
                state['last_backup']=await asyncio.to_thread(backup,db,Path(runtime)/'backups',day)
                state['error']=None
            except Exception:state['error']='自动备份失败，请检查磁盘空间或目录权限'
            await asyncio.sleep(3600)
    @app.on_event('startup')
    async def start():
        nonlocal task
        task=asyncio.create_task(loop())
    @app.on_event('shutdown')
    async def stop():
        if task:
            task.cancel()
            try:await task
            except asyncio.CancelledError:pass
    @app.get('/api/operations')
    def status():return dict(state,startup_enabled=startup(),backup_retention=14)
    @app.post('/api/operations/startup')
    async def set_startup(request:Request):
        body=await request.json()
        if type(body.get('enabled')) is not bool:raise ValueError('启动设置无效')
        startup(body['enabled']);return status()
