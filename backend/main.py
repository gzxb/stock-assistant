"""Application entry point."""
import json
import socket
import os
from urllib.request import build_opener, ProxyHandler
from pathlib import Path
import uvicorn
from app import create_app
from runtime_lock import runtime_lock
from storage_migrations import upgrade_offline


def existing_service(path):
    try:
        with build_opener(ProxyHandler({})).open('http://127.0.0.1:'+str(saved_port(path))+'/api/health',timeout=.5) as response:
            return json.loads(response.read(8192)).get('application')=='stock-assistant'
    except (OSError,ValueError):return False

ADDRESS_FILE=Path(__file__).resolve().parent.parent/'runtime'/'server.json'


def saved_port(path=ADDRESS_FILE):
    try:
        port=json.loads(path.read_text(encoding='utf-8-sig')).get('port')
        if type(port) is int and 1024<=port<=65535:return port
    except (OSError,ValueError,AttributeError):pass
    return 8765


def bind_local(path=ADDRESS_FILE):
    """Bind before app startup so a reserved port cannot trigger orphaned jobs."""
    for port in dict.fromkeys([saved_port(path),8765,*range(18765,18775)]):
        listener=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
        try:
            if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):
                listener.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            listener.bind(('127.0.0.1',port));listener.listen(2048);listener.setblocking(False)
            return port,listener
        except OSError:listener.close()
    raise RuntimeError('本地服务端口均不可用，请关闭其他重复启动后重试；未修改系统网络设置。')


def main():
    runtime=Path(os.environ.get('STOCK_RUNTIME',ADDRESS_FILE.parent))
    address=runtime/'server.json'
    if existing_service(address):raise RuntimeError('旧服务仍在运行，请先关闭旧服务再启动新版；数据库未升级。')
    port,listener=bind_local(address)
    with listener, runtime_lock(runtime):
        runtime.mkdir(parents=True,exist_ok=True)
        migration=upgrade_offline(runtime/'app.db')
        try:
            application=create_app(runtime)
        except Exception:
            if migration:
                # No server/jobs have started. Restore the coherent 1101 backup
                # by atomic replacement, retaining the original recovery backup.
                import shutil
                recovery=runtime/'upgrade-rollback.pending'
                shutil.copyfile(migration['rollback'],recovery)
                recovery.replace(runtime/'app.db')
            raise
        pending=address.with_suffix('.tmp')
        pending.write_text(json.dumps(dict(port=port)),encoding='utf-8')
        pending.replace(address)
        uvicorn.Server(uvicorn.Config(application,host='127.0.0.1',port=port)).run(sockets=[listener])


if __name__ == "__main__":
    main()
