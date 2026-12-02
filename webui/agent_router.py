"""
webui/agent_router.py — 统一 8088 WebUI 多 Agent API 路由器

- 主进程自身已加载的 AGENT_ID（默认 mi）直接本地直调零开销；
- 切换到其他 Agent（如 sister）时，懒加载并复用持久化 webui.agent_worker 子进程通过 JSON-Lines RPC 查询。
"""
import atexit
import json
import os
import subprocess
import sys
import threading
import uuid

from config import AGENT_ID as ACTIVE_AGENT_ID, BASE_DIR, DEFAULT_AGENT_ID, list_available_agents
from webui.agent_worker import HANDLERS as LOCAL_HANDLERS, invoke_handler

_WORKER_CLIENTS: dict[str, "AgentWorkerClient"] = {}
_CLIENTS_LOCK = threading.Lock()


class AgentWorkerClient:
    """单个非默认 Agent 的持久化 stdio JSON-RPC 客户端。"""

    def __init__(self, agent_id: str):
        self.agent_id = agent_id
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None

    def _ensure_proc(self):
        if self._proc is not None and self._proc.poll() is None:
            return
        env = os.environ.copy()
        env["QQ_AGENT_ID"] = self.agent_id
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        self._proc = subprocess.Popen(
            [sys.executable, "-B", "-m", "webui.agent_worker"],
            cwd=BASE_DIR,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=None,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )

    def close(self):
        with self._lock:
            if self._proc is not None:
                try:
                    self._proc.terminate()
                    self._proc.wait(timeout=2.0)
                except Exception:
                    try:
                        self._proc.kill()
                    except Exception:
                        pass
                self._proc = None

    def call(self, fn_name: str, kwargs: dict) -> dict:
        payload = json.dumps(
            {"id": uuid.uuid4().hex[:12], "fn": fn_name, "kwargs": kwargs or {}},
            ensure_ascii=False,
        )
        with self._lock:
            last_err = None
            for attempt in range(2):
                handed_to_worker = False
                try:
                    self._ensure_proc()
                    assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
                    handed_to_worker = True
                    self._proc.stdin.write(payload + "\n")
                    self._proc.stdin.flush()
                    line = self._proc.stdout.readline()
                    if not line:
                        raise EOFError("agent_worker closed stdout")
                    resp = json.loads(line)
                    if resp.get("ok"):
                        return resp.get("result") or {"success": True}
                    return {"success": False, "error": resp.get("error", "worker_error")}
                except Exception as e:
                    last_err = e
                    try:
                        if self._proc is not None:
                            self._proc.kill()
                    except Exception:
                        pass
                    self._proc = None
                    if handed_to_worker and fn_name == "manage_sandbox_studio_api" and kwargs.get("action") != "probe_runtime":
                        # The worker may have committed a work before the response pipe closed.
                        return {"success": False, "error": "工坊操作结果未确认，请刷新作品柜查看"}
                    if (handed_to_worker and fn_name == "manage_sandbox_showcase_api"
                            and str(kwargs.get("action", "")).strip().lower() != "preview_command"):
                        return {"success": False, "error": "展馆操作结果未确认，请刷新推送状态查看"}
                    if attempt == 0:
                        continue
            return {"success": False, "error": f"Agent({self.agent_id}) worker 通信失败: {last_err}"}


def _shutdown_all_workers():
    with _CLIENTS_LOCK:
        for client in list(_WORKER_CLIENTS.values()):
            client.close()
        _WORKER_CLIENTS.clear()


atexit.register(_shutdown_all_workers)


def _get_worker_client(agent_id: str) -> AgentWorkerClient:
    with _CLIENTS_LOCK:
        client = _WORKER_CLIENTS.get(agent_id)
        if client is None:
            client = AgentWorkerClient(agent_id)
            _WORKER_CLIENTS[agent_id] = client
        return client


def list_agents_payload() -> dict:
    agents = list_available_agents()
    return {
        "success": True,
        "default_agent": DEFAULT_AGENT_ID,
        "active_process_agent": ACTIVE_AGENT_ID,
        "agents": agents,
    }


def dispatch_webui_api(agent_id: str, fn_name: str, **kwargs) -> dict:
    """将 WebUI API 请求按 agent_id 路由至本进程或对应 Agent 工作子进程。"""
    target_id = str(agent_id or "").strip().lower() or ACTIVE_AGENT_ID
    known_ids = {a["agent_id"] for a in list_available_agents()}
    if target_id not in known_ids:
        return {"success": False, "error": f"未知智能体 '{target_id}'"}

    if fn_name not in LOCAL_HANDLERS:
        return {"success": False, "error": f"未知 WebUI 接口 '{fn_name}'"}

    if target_id == ACTIVE_AGENT_ID:
        return invoke_handler(fn_name, **kwargs)

    return _get_worker_client(target_id).call(fn_name, kwargs)
