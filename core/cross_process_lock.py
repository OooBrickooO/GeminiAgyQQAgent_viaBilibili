"""
core/cross_process_lock.py — 跨进程全机 AGY 并发槽池 (B1 多 Agent 协同防 OOM)

职责：
- 在保留单个 Agent 进程内本地软上限 (local_limit) 的同时，通过 POSIX fcntl.flock 文件槽池
  将同一宿主机上全部 Agent 进程同时运行的 agy 推理总数硬封顶为 global_limit；
- Windows 开发环境无 fcntl 时平滑降级为进程内 asyncio.Semaphore，保证跨平台导入与测试可用。
"""
import asyncio
import os
import tempfile

try:
    import fcntl
    HAS_FCNTL = True
except ImportError:
    fcntl = None
    HAS_FCNTL = False


class CrossProcessAgySemaphore:
    """进程内 Semaphore + 跨进程 flock 文件槽的双层异步并发控制器。"""

    def __init__(
        self,
        local_limit: int = 4,
        global_limit: int = 6,
        slot_dir: str = None,
        agent_id: str = None,
    ):
        self.local_limit = max(1, int(local_limit or 1))
        self.global_limit = max(1, int(global_limit or 1))
        self.slot_dir = slot_dir or os.path.join(tempfile.gettempdir(), "qqagent_agy_slots")
        self.agent_id = str(agent_id or os.environ.get("QQ_AGENT_ID", "mi") or "mi").strip()
        self._local_sem = asyncio.Semaphore(self.local_limit)
        self._task_slots: dict[int, list[tuple[int, int]]] = {}

    def locked(self) -> bool:
        """兼容 asyncio.Semaphore.locked()：指示本进程本地并发槽是否已满。"""
        return self._local_sem.locked()

    def _try_acquire_posix_slot(self) -> tuple[int, int] | None:
        if not HAS_FCNTL:
            return None
        os.makedirs(self.slot_dir, exist_ok=True)
        for idx in range(self.global_limit):
            path = os.path.join(self.slot_dir, f"slot_{idx}.lock")
            fd = None
            try:
                fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o666)
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                try:
                    os.ftruncate(fd, 0)
                    os.lseek(fd, 0, os.SEEK_SET)
                    os.write(fd, f"{os.getpid()}:{self.agent_id}\n".encode("utf-8", errors="ignore"))
                except OSError:
                    pass
                return idx, fd
            except OSError:
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
        return None

    async def __aenter__(self):
        await self._local_sem.acquire()
        task = asyncio.current_task()
        tid = id(task) if task is not None else 0
        try:
            if HAS_FCNTL:
                while True:
                    acquired = self._try_acquire_posix_slot()
                    if acquired is not None:
                        self._task_slots.setdefault(tid, []).append(acquired)
                        break
                    await asyncio.sleep(0.15)
        except BaseException:
            self._local_sem.release()
            raise
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        task = asyncio.current_task()
        tid = id(task) if task is not None else 0
        stack = self._task_slots.get(tid)
        if stack:
            _idx, fd = stack.pop()
            if not stack:
                self._task_slots.pop(tid, None)
            if HAS_FCNTL and fd is not None:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
                try:
                    os.close(fd)
                except OSError:
                    pass
        self._local_sem.release()
        return False
