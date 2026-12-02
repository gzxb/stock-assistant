"""Application entry point."""
import json
import socket
from pathlib import Path
import uvicorn
from app import create_app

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
    port,listener=bind_local()
    with listener:
        ADDRESS_FILE.parent.mkdir(parents=True,exist_ok=True)
        pending=ADDRESS_FILE.with_suffix('.tmp')
        pending.write_text(json.dumps(dict(port=port)),encoding='utf-8')
        pending.replace(ADDRESS_FILE)
        uvicorn.Server(uvicorn.Config(create_app(),host='127.0.0.1',port=port)).run(sockets=[listener])


if __name__ == "__main__":
    main()
