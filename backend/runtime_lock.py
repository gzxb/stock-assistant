"""One cooperating application process owns a runtime for its entire lifetime."""
import os
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def runtime_lock(folder):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    handle=open(folder/'service.lock','a+b')
    acquired=False
    try:
        handle.seek(0,2)
        if handle.tell()==0:handle.write(b'0');handle.flush()
        handle.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            acquired=True
        except OSError:raise ValueError('此数据目录已有服务运行，请关闭旧服务后再启动')
        yield
    finally:
        if acquired:
            handle.seek(0)
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(),fcntl.LOCK_UN)
        handle.close()
