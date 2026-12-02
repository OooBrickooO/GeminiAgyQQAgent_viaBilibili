"""
webui/agent_worker.py — WebUI 多 Agent 隔离工作子进程 (JSON-Lines Stdio RPC)

由 webui/agent_router.py 按 QQ_AGENT_ID=<id> 拉起，在独立进程内加载指定 Agent 的 Profile、
数据目录与日志目录，避免单进程静态导入串台；所有业务模块打印统一重定向至 stderr，保证 stdout
JSON-RPC 响应行绝对纯净。
"""
import contextlib
import json
import os
import sys

# 确保仓库根目录在 sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

_ORIG_STDOUT = sys.stdout
for stream in (_ORIG_STDOUT, sys.stderr):
    reconfigure = getattr(stream, "reconfigure", None)
    if callable(reconfigure):
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass

with contextlib.redirect_stdout(sys.stderr):
    from config import ensure_agent_runtime_dirs
    from webui.api.affection_api import get_affection_data, manage_affection_api
    from webui.api.deskpet_api import get_deskpet_overview_api, manage_deskpet_api
    from webui.api.effort_api import get_low_effort_overview, manage_low_effort_api
    from webui.api.graph_api import get_mind_graph_data
    from webui.api.libido_api import get_libido_overview, manage_libido_api
    from webui.api.logs_api import get_recent_logs
    from webui.api.memory_api import (
        delete_mid_term_memory_api,
        delete_permanent_fact_api,
        get_mid_term_memories,
        get_permanent_facts,
        simulate_fts_search,
    )
    from webui.api.mood_api import get_mood_details
    from webui.api.plasticity_api import get_plasticity_overview, manage_plasticity_api
    from webui.api.qzone_care_api import get_qzone_care_overview, manage_qzone_special_care_api
    from webui.api.sandbox_api import (
        get_sandbox_artifact_payload,
        get_sandbox_overview,
        get_sandbox_public_snapshot,
        get_sandbox_showcase_file_payload,
        get_sandbox_showcase_overview,
        get_sandbox_studio_overview,
        get_sandbox_studio_public_snapshot,
        manage_sandbox_api,
        manage_sandbox_showcase_api,
        manage_sandbox_studio_api,
    )
    from webui.api.sister_api import get_sister_overview, trigger_sister_chat_api
    from webui.api.status_api import get_system_status
    from webui.api.whitelist_api import (
        get_whitelist_overview,
        manage_bot_whitelist_api,
        manage_group_whitelist_api,
    )

HANDLERS = {
    "get_system_status": get_system_status,
    "get_mood_details": get_mood_details,
    "get_affection_data": get_affection_data,
    "manage_affection_api": manage_affection_api,
    "get_permanent_facts": get_permanent_facts,
    "delete_permanent_fact_api": delete_permanent_fact_api,
    "simulate_fts_search": simulate_fts_search,
    "get_mid_term_memories": get_mid_term_memories,
    "delete_mid_term_memory_api": delete_mid_term_memory_api,
    "get_recent_logs": get_recent_logs,
    "get_mind_graph_data": get_mind_graph_data,
    "get_whitelist_overview": get_whitelist_overview,
    "manage_group_whitelist_api": manage_group_whitelist_api,
    "manage_bot_whitelist_api": manage_bot_whitelist_api,
    "get_qzone_care_overview": get_qzone_care_overview,
    "manage_qzone_special_care_api": manage_qzone_special_care_api,
    "get_low_effort_overview": get_low_effort_overview,
    "manage_low_effort_api": manage_low_effort_api,
    "get_libido_overview": get_libido_overview,
    "manage_libido_api": manage_libido_api,
    "get_plasticity_overview": get_plasticity_overview,
    "manage_plasticity_api": manage_plasticity_api,
    "get_sandbox_overview": get_sandbox_overview,
    "get_sandbox_public_snapshot": get_sandbox_public_snapshot,
    "manage_sandbox_api": manage_sandbox_api,
    "get_sandbox_studio_overview": get_sandbox_studio_overview,
    "get_sandbox_studio_public_snapshot": get_sandbox_studio_public_snapshot,
    "manage_sandbox_studio_api": manage_sandbox_studio_api,
    "get_sandbox_artifact_payload": get_sandbox_artifact_payload,
    "get_sandbox_showcase_overview": get_sandbox_showcase_overview,
    "manage_sandbox_showcase_api": manage_sandbox_showcase_api,
    "get_sandbox_showcase_file_payload": get_sandbox_showcase_file_payload,
    "get_deskpet_overview_api": get_deskpet_overview_api,
    "manage_deskpet_api": manage_deskpet_api,
    "get_sister_overview": get_sister_overview,
    "trigger_sister_chat_api": trigger_sister_chat_api,
}


def invoke_handler(fn_name, **kwargs):
    # Sandbox transactions create only their own files. Legacy writers
    # and the SQLite-backed search/inspection handlers need the agent's data directory.
    if (fn_name not in ("manage_sandbox_api", "manage_sandbox_studio_api", "manage_sandbox_showcase_api")
            and (fn_name.startswith(("manage_", "delete_", "trigger_"))
                 or fn_name in ("get_permanent_facts", "simulate_fts_search"))):
        ensure_agent_runtime_dirs()
    return HANDLERS[fn_name](**kwargs)


def main():
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        req_id = None
        try:
            req = json.loads(line)
            req_id = req.get("id")
            fn_name = str(req.get("fn") or "").strip()
            kwargs = req.get("kwargs") or {}
            if fn_name not in HANDLERS:
                resp = {"id": req_id, "ok": False, "error": f"unknown handler: {fn_name}"}
            else:
                with contextlib.redirect_stdout(sys.stderr):
                    result = invoke_handler(fn_name, **kwargs)
                resp = {"id": req_id, "ok": True, "result": result}
        except Exception as e:
            resp = {"id": req_id, "ok": False, "error": f"{type(e).__name__}: {e}"}

        _ORIG_STDOUT.write(json.dumps(resp, ensure_ascii=False) + "\n")
        _ORIG_STDOUT.flush()


if __name__ == "__main__":
    main()
