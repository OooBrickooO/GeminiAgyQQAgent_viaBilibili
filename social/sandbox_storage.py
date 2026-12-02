"""小屋和工坊使用各自的文件锁，读者始终看到完整的 JSON 版本。"""
from contextlib import contextmanager
import json
import os
import tempfile
import time


@contextmanager
def state_lock(path, thread_lock):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with thread_lock, open(str(path) + ".lock", "a+b") as handle:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
        # Closing this handle also releases its process lock on both platforms.
        yield


def save_json(path, state):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".sandbox-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        deadline = time.monotonic() + 2
        while True:
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if os.name != "nt" or time.monotonic() >= deadline:
                    raise
                time.sleep(.015)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
