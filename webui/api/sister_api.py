"""
webui/api/sister_api.py — WebUI 双姐妹私聊小看板、差异化分工摘要与手动触发测试接口 (V5.6)
"""
from typing import Any, Dict

import httpx

from config import AGENT_ID, AGENT_NAME, INTERNAL_BUBBLE_PORT, NAPCAT_TOKEN
from core.sister_chat import get_sister_chat_status


def get_sister_overview() -> Dict[str, Any]:
    """返回当前 Agent 的姐妹私聊状态、今日频次、冷却倒计时、角色分工与近期历史记录。"""
    status = get_sister_chat_status()
    return {
        "success": True,
        "agent_id": AGENT_ID,
        "agent_name": AGENT_NAME,
        **status,
    }


def trigger_sister_chat_api(topic_hint: str = "", force: str = "1") -> Dict[str, Any]:
    """
    通过本机气泡网关 (INTERNAL_BUBBLE_PORT) 向对应 Agent 的常驻守护进程发送手动触发姐妹私聊指令。
    """
    force_flag = str(force or "1").strip().lower() not in ("0", "false", "no", "off")
    clean_topic = str(topic_hint or "").strip()[:240]
    url = f"http://127.0.0.1:{INTERNAL_BUBBLE_PORT}/trigger_sister_chat"
    headers = {
        "Authorization": f"Bearer {NAPCAT_TOKEN}",
        "Content-Type": "application/json; charset=utf-8",
    }
    payload = {
        "topic_hint": clean_topic,
        "reason": f"WebUI 手动触发（话题：{clean_topic[:24]}）" if clean_topic else "WebUI 手动触发测试",
        "force": force_flag,
    }
    try:
        with httpx.Client(timeout=6.0, trust_env=False) as client:
            resp = client.post(url, json=payload, headers=headers)
        if resp.status_code != 200:
            return {
                "success": False,
                "error": f"守护进程返回 HTTP {resp.status_code}: {resp.text[:160]}",
            }
        data = resp.json()
        if not data.get("ok"):
            return {
                "success": False,
                "error": str(data.get("reason") or data.get("error") or "当前未能触发姐妹私聊"),
            }
        overview = get_sister_overview()
        overview["message"] = str(data.get("message") or "已成功触发三轮姐妹私聊！")
        return overview
    except Exception as e:
        return {
            "success": False,
            "error": (
                f"无法连接 [{AGENT_ID}/{AGENT_NAME}] 的本机守护端口 :{INTERNAL_BUBBLE_PORT}，"
                f"请确认 qqagent@{AGENT_ID} 服务正在运行 ({e})"
            ),
        }
