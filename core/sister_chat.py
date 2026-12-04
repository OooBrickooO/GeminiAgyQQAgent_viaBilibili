"""
core/sister_chat.py — 双姐妹私聊悄悄话三轮状态机与 A/B/D 触发协调引擎 (V5.6)

核心设计：
1. 严格 3 轮完整对话（发起方第 1/3 轮 -> 接收方第 1/3 轮 -> 2/3 -> 2/3 -> 3/3 -> 3/3），
   每轮均明确告知当前轮次与总轮次，引导直奔主题、充分利用每一轮，严禁“在吗/干嘛呢”空转；
2. 双冷却分离防死循环且兼容手动测试：
   - outbound_cooldown_until (默认 5400s = 1.5h)：任一轮会话结束后双方均进入 1.5h 主动发起冷却；
   - inbound_cooldown_until (默认 120s)：达到第 3/3 轮后短暂屏蔽尾包防乒乓回声，同时允许主人手动测试随时重新发起；
3. 持久化状态至 CHAT_STATE_FILE['_sister_chat_meta']，供 WebUI 实时展示与重启恢复；
4. 三大事件/保底触发器：
   - Trigger A (mood)：7D 情绪波动显著（委屈/吃醋/担心偏高或开心/得意爆棚）找姐妹吐槽/炫耀；
   - Trigger B (group_recap)：同群热闹会话结束后的后台私下复盘吃瓜（确定性分时错峰防双边同时开麦）；
   - Trigger D (fallback)：白天长时间无姐妹私聊时的轻量保底“姐妹茶话会”。
"""
import asyncio
import datetime
import json
import os
from pathlib import Path
import random
import re
import time
from typing import Any, Callable, Dict, Optional, Tuple

from config import (
    AGENT_FULL_NAME,
    AGENT_ID,
    AGENT_NAME,
    AGENT_PERSONA_TEXT,
    AGENTS_DIR,
    BOT_QQ,
    CHAT_STATE_FILE,
    FEATURE_GAMES,
    FEATURE_SANDBOX,
    SISTER_AGENTS,
    SISTER_INTERACTION_CFG,
    SISTER_PRIVATE_CHAT_CFG,
    get_allowed_groups,
    get_sister_info,
)
from core import free_api_gateway

# 防止同进程内重复挂起多个延迟触发任务
_PENDING_DELAYED_TRIGGERS: set[str] = set()
# 仅保留本场上一句已确认发出的云端回复，供下一句承接；私聊归档不随提示词回传。
_LAST_SISTER_REPLY: dict[str, str] = {}
# 入口注入串门回调，核心会话状态机不依赖 social。
on_sister_visit: Optional[Callable[[str], object]] = None


def _beijing_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=8)


def _fmt_bj_time(ts: float) -> str:
    if not ts:
        return "-"
    try:
        dt = datetime.datetime.fromtimestamp(float(ts), datetime.timezone.utc) + datetime.timedelta(hours=8)
        return dt.strftime("%Y-%m-%d %H:%M")
    except Exception:
        return "-"


def get_primary_sister() -> Optional[Dict[str, Any]]:
    """返回当前 Agent 配置的首位有效自家姐妹信息。"""
    for s in SISTER_AGENTS or []:
        if not isinstance(s, dict):
            continue
        sqq = str(s.get("qq", "")).strip()
        if sqq and sqq.isdigit() and sqq not in ("0", "0000000000") and sqq != str(BOT_QQ):
            return s
    return None


def get_sister_chat_config() -> Dict[str, Any]:
    """合并返回姐妹私聊核心配置（带安全边界）。"""
    cfg = dict(SISTER_PRIVATE_CHAT_CFG or {})
    legacy_max = int(SISTER_INTERACTION_CFG.get("private_max_turns", 3) or 3)
    triggers = dict(cfg.get("triggers") or {})
    return {
        "enabled": bool(SISTER_INTERACTION_CFG.get("enabled", True))
        and bool(SISTER_INTERACTION_CFG.get("private_enabled", True))
        and bool(cfg.get("enabled", True)),
        "max_rounds": max(1, min(6, int(cfg.get("max_rounds", legacy_max) or 3))),
        "daily_limit": max(1, min(20, int(cfg.get("daily_limit", 6) or 6))),
        "session_cooldown_sec": max(300.0, float(cfg.get("session_cooldown_sec", 5400.0) or 5400.0)),
        "inbound_cooldown_sec": max(30.0, float(cfg.get("inbound_cooldown_sec", 120.0) or 120.0)),
        "active_session_ttl_sec": max(180.0, float(cfg.get("active_session_ttl_sec", 900.0) or 900.0)),
        "quiet_start_hour": int(cfg.get("quiet_start_hour", 23)),
        "quiet_start_min": int(cfg.get("quiet_start_min", 30)),
        "quiet_end_hour": int(cfg.get("quiet_end_hour", 7)),
        "quiet_end_min": int(cfg.get("quiet_end_min", 30)),
        "triggers": {
            "mood_enabled": bool(triggers.get("mood_enabled", True)),
            "mood_neg_dim_threshold": float(triggers.get("mood_neg_dim_threshold", 55.0)),
            "mood_low_threshold": float(triggers.get("mood_low_threshold", 42.0)),
            "mood_pos_dim_threshold": float(triggers.get("mood_pos_dim_threshold", 75.0)),
            "mood_high_threshold": float(triggers.get("mood_high_threshold", 82.0)),
            "group_recap_enabled": bool(triggers.get("group_recap_enabled", True)),
            "group_recap_min_turns": max(2, int(triggers.get("group_recap_min_turns", 4))),
            "group_recap_resonance_threshold": float(triggers.get("group_recap_resonance_threshold", 5.0)),
            "group_recap_prob": float(triggers.get("group_recap_prob", 0.42)),
            "fallback_enabled": bool(triggers.get("fallback_enabled", True)),
            "fallback_idle_hours": max(1.5, float(triggers.get("fallback_idle_hours", 3.5))),
        },
        "stagger_delay_min_sec": float(cfg.get("stagger_delay_min_sec", 12.0)),
        "stagger_delay_max_sec": float(cfg.get("stagger_delay_max_sec", 35.0)),
    }


def is_sister_quiet_hours(now_bj: Optional[datetime.datetime] = None) -> bool:
    """判断当前是否处于姐妹私聊夜间静默时段（默认 23:30 ~ 07:30）。"""
    cfg = get_sister_chat_config()
    dt = now_bj or _beijing_now()
    hm = dt.hour * 60 + dt.minute
    start_hm = cfg["quiet_start_hour"] * 60 + cfg["quiet_start_min"]
    end_hm = cfg["quiet_end_hour"] * 60 + cfg["quiet_end_min"]
    if start_hm > end_hm:
        return hm >= start_hm or hm < end_hm
    return start_hm <= hm < end_hm


def _default_sister_meta(today_str: str) -> Dict[str, Any]:
    return {
        "today_date": today_str,
        "today_sessions": 0,
        "today_initiated": 0,
        "active_session": None,
        "outbound_cooldown_until": 0.0,
        "inbound_cooldown_until": 0.0,
        "last_session_start_ts": 0.0,
        "last_session_end_ts": 0.0,
        "recent_sessions": [],
    }


def load_sister_chat_meta() -> Dict[str, Any]:
    """从 CHAT_STATE_FILE 热读取 _sister_chat_meta（自动跨天重置日计数，保留冷却与历史日志）。"""
    today_str = _beijing_now().strftime("%Y-%m-%d")
    meta = _default_sister_meta(today_str)
    if not os.path.exists(CHAT_STATE_FILE):
        return meta
    try:
        with open(CHAT_STATE_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        saved = raw.get("_sister_chat_meta") if isinstance(raw, dict) else None
        if not isinstance(saved, dict):
            return meta
        if saved.get("today_date") == today_str:
            meta.update(saved)
        else:
            # 跨天重置当日计数，保留历史与时间轴
            meta["active_session"] = saved.get("active_session")
            meta["outbound_cooldown_until"] = float(saved.get("outbound_cooldown_until", 0.0) or 0.0)
            meta["inbound_cooldown_until"] = float(saved.get("inbound_cooldown_until", 0.0) or 0.0)
            meta["last_session_start_ts"] = float(saved.get("last_session_start_ts", 0.0) or 0.0)
            meta["last_session_end_ts"] = float(saved.get("last_session_end_ts", 0.0) or 0.0)
            meta["recent_sessions"] = list(saved.get("recent_sessions") or [])[-15:]
        if not isinstance(meta.get("recent_sessions"), list):
            meta["recent_sessions"] = []
        return meta
    except Exception:
        return meta


def save_sister_chat_meta(meta: Dict[str, Any], *, visiting_sister_qq: str = "") -> None:
    """原子更新 _sister_chat_meta 至 CHAT_STATE_FILE。"""
    try:
        data: Dict[str, Any] = {}
        if os.path.exists(CHAT_STATE_FILE):
            try:
                with open(CHAT_STATE_FILE, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    data = loaded
            except Exception:
                data = {}
        if isinstance(meta.get("recent_sessions"), list) and len(meta["recent_sessions"]) > 15:
            meta["recent_sessions"] = meta["recent_sessions"][-15:]
        data["_sister_chat_meta"] = meta
        os.makedirs(os.path.dirname(os.path.abspath(CHAT_STATE_FILE)), exist_ok=True)
        tmp = f"{CHAT_STATE_FILE}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, CHAT_STATE_FILE)
    except Exception as e:
        print(f"⚠️ [sister_chat] 保存姐妹私聊状态失败: {e}")
        return
    if visiting_sister_qq and FEATURE_SANDBOX and on_sister_visit is not None:
        sister = get_sister_info(visiting_sister_qq)
        if sister:
            try:
                on_sister_visit(sister.get("name") or sister.get("full_name") or "姐妹")
            except Exception as e:
                print(f"⚠️ [sister_chat] 小屋串门记录失败: {e}")


def _expire_stale_session_if_needed(meta: Dict[str, Any], now_ts: float, cfg: Dict[str, Any]) -> bool:
    """若存在超过 active_session_ttl_sec 无活动的会话，自动归档收尾。返回是否发生了变更。"""
    active = meta.get("active_session")
    if not isinstance(active, dict):
        return False
    last_act = float(active.get("last_activity_at", active.get("started_at", 0.0)) or 0.0)
    if last_act > 0 and (now_ts - last_act) >= cfg["active_session_ttl_sec"]:
        meta["active_session"] = None
        meta["last_session_end_ts"] = max(float(meta.get("last_session_end_ts", 0.0) or 0.0), last_act)
        meta["outbound_cooldown_until"] = max(
            float(meta.get("outbound_cooldown_until", 0.0) or 0.0),
            last_act + cfg["session_cooldown_sec"],
        )
        return True
    return False


def _append_session_history(
    meta: Dict[str, Any],
    *,
    role: str,
    sister_qq: str,
    sister_name: str,
    trigger_kind: str,
    trigger_reason: str,
    turns_sent: int,
    now_ts: float,
) -> None:
    rec = {
        "ts": round(now_ts, 1),
        "time_str": _fmt_bj_time(now_ts),
        "role": role,
        "sister_qq": str(sister_qq),
        "sister_name": str(sister_name),
        "trigger_kind": str(trigger_kind),
        "trigger_reason": str(trigger_reason or "")[:120],
        "turns_sent": int(turns_sent),
    }
    hist = meta.setdefault("recent_sessions", [])
    hist.append(rec)
    meta["recent_sessions"] = hist[-15:]


def _update_latest_session_turns(meta: Dict[str, Any], sister_qq: str, turns_sent: int) -> None:
    hist = meta.get("recent_sessions")
    if isinstance(hist, list) and hist:
        last = hist[-1]
        if isinstance(last, dict) and str(last.get("sister_qq")) == str(sister_qq):
            last["turns_sent"] = max(int(last.get("turns_sent", 0) or 0), int(turns_sent))


# ============================================================
# 1. 接收姐妹私聊门控（严格 3 轮，不吞多气泡，防乒乓回声）
# ============================================================
def evaluate_inbound_sister_private_turn(
    sender_id_str: str,
    nickname: str = "",
    now_ts: Optional[float] = None,
) -> Tuple[bool, int, int, bool, str]:
    """
    评估收到的姐妹私聊消息是否允许唤醒回复。
    返回: (allowed, cur_turn, max_rounds, is_final, role)
    - 若当前已有 active_session（我方刚发起第 1 轮，或正处于第 1/2 轮）：推进下一轮次；
    - 若当前无 active_session 且未在 120s 尾包回声冷却内：开启新一轮 receiver 会话（计第 1/3 轮），
      同时刷新我方 outbound_cooldown_until，防止我方在对方刚聊完时又另起炉灶。
    """
    cfg = get_sister_chat_config()
    max_rounds = cfg["max_rounds"]
    if not cfg["enabled"]:
        return False, 0, max_rounds, False, "disabled"

    now = time.time() if now_ts is None else float(now_ts)
    meta = load_sister_chat_meta()
    changed = _expire_stale_session_if_needed(meta, now, cfg)

    uid = str(sender_id_str).strip()
    sis_info = get_sister_info(uid, nickname) or {}
    s_name = str(sis_info.get("name") or nickname or uid)

    active = meta.get("active_session")
    # 情况 A：处于进行中的会话
    if isinstance(active, dict) and str(active.get("sister_qq", "")) == uid:
        cur_sent = int(active.get("turns_sent", 0) or 0)
        eff_max = max(1, int(active.get("max_rounds", max_rounds) or max_rounds))
        if cur_sent >= eff_max:
            meta["active_session"] = None
            meta["last_session_end_ts"] = now
            meta["inbound_cooldown_until"] = now + cfg["inbound_cooldown_sec"]
            meta["outbound_cooldown_until"] = max(
                float(meta.get("outbound_cooldown_until", 0.0) or 0.0),
                now + cfg["session_cooldown_sec"],
            )
            save_sister_chat_meta(meta)
            return False, cur_sent, eff_max, False, str(active.get("role", "receiver"))

        next_turn = cur_sent + 1
        role = str(active.get("role", "receiver"))
        is_final = next_turn >= eff_max
        active["turns_sent"] = next_turn
        active["last_activity_at"] = now
        _update_latest_session_turns(meta, uid, next_turn)

        if is_final:
            meta["active_session"] = None
            meta["last_session_end_ts"] = now
            meta["inbound_cooldown_until"] = now + cfg["inbound_cooldown_sec"]
            meta["outbound_cooldown_until"] = max(
                float(meta.get("outbound_cooldown_until", 0.0) or 0.0),
                now + cfg["session_cooldown_sec"],
            )
        save_sister_chat_meta(meta)
        return True, next_turn, eff_max, is_final, role

    # 情况 B：无活跃会话 -> 检查是否处于刚结束的尾包回声保护期 (120s)
    if now < float(meta.get("inbound_cooldown_until", 0.0) or 0.0):
        if changed:
            save_sister_chat_meta(meta)
        return False, max_rounds, max_rounds, False, "cooldown"

    # 硬安全护栏：防止极端异常下的日内无限互发（允许比主动上限多 4 次以兼容主人手动测试）
    if int(meta.get("today_sessions", 0) or 0) >= (cfg["daily_limit"] + 4):
        if changed:
            save_sister_chat_meta(meta)
        return False, max_rounds, max_rounds, False, "daily_hard_cap"

    # 开启全新接收会话（计入第 1/3 轮，并同步锁定我方主动发起冷却）
    _LAST_SISTER_REPLY.pop(uid, None)
    is_final = 1 >= max_rounds
    meta["today_sessions"] = int(meta.get("today_sessions", 0) or 0) + 1
    meta["last_session_start_ts"] = now
    meta["outbound_cooldown_until"] = max(
        float(meta.get("outbound_cooldown_until", 0.0) or 0.0),
        now + cfg["session_cooldown_sec"],
    )
    _append_session_history(
        meta,
        role="receiver",
        sister_qq=uid,
        sister_name=s_name,
        trigger_kind="inbound",
        trigger_reason=f"收到{s_name}主动发来的悄悄话",
        turns_sent=1,
        now_ts=now,
    )
    if is_final:
        meta["active_session"] = None
        meta["last_session_end_ts"] = now
        meta["inbound_cooldown_until"] = now + cfg["inbound_cooldown_sec"]
    else:
        meta["active_session"] = {
            "sister_qq": uid,
            "role": "receiver",
            "turns_sent": 1,
            "max_rounds": max_rounds,
            "started_at": now,
            "last_activity_at": now,
            "trigger_kind": "inbound",
            "trigger_reason": f"收到{s_name}主动发来的悄悄话",
        }
    save_sister_chat_meta(meta, visiting_sister_qq=uid)
    return True, 1, max_rounds, is_final, "receiver"


def build_sister_turn_guidance(
    s_label: str,
    s_name: str,
    sender_id: str,
    cur_turn: int,
    max_rounds: int,
    is_final: bool,
    role: str = "receiver",
) -> str:
    """生成高密度、充分利用 3 轮额度的姐妹私聊情境引导。"""
    remaining_after = max(0, max_rounds - cur_turn)
    if cur_turn == 1 and role == "initiator":
        return (
            f"你主动找{s_label} {s_name}开聊，这是第 1/{max_rounds} 轮。直接说起这件事，"
            + ("留个具体话头给她接。" if remaining_after else "用一句完整的话说出心意。")
        )
    if cur_turn == 1 and not is_final:
        return (
            f"【姐妹私聊悄悄话 · 第 1/{max_rounds} 轮】：这是你的{s_label} {s_name}({sender_id}) 发来的私聊。\n"
            f"⚠️【三轮充分利用提醒】：你们本次姐妹私聊**总共只有 {max_rounds} 轮机会**（本轮回复算第 1 轮，之后还剩 {remaining_after} 轮）。"
            "请珍惜回合，直接接住她的话题核心、给出真实想法/吐槽/关心或抛出有意思的延伸，**千万别只回“在呀/嗯嗯/怎么了”浪费一轮**！"
        )
    if not is_final:
        return (
            f"【姐妹私聊悄悄话 · 第 {cur_turn}/{max_rounds} 轮】：你的{s_label} {s_name}({sender_id}) 接着刚才的话题回复你了。\n"
            f"⚠️【三轮充分利用提醒】：本轮过后你们**只剩最后 {remaining_after} 轮**对话机会，请把最想聊透的想法、吐槽或小建议大方说出来，保持自然松弛的姐妹口吻，勿机械 @ 她。"
        )
    if role == "initiator":
        return (
            f"【姐妹私聊悄悄话 · 最后一轮 第 {cur_turn}/{max_rounds} 轮】：这是你在本次姐妹私聊里的**最后一轮发言**（对方看完后只会再做最后一次简短收尾）。\n"
            "请把最后想叮嘱、吐槽或回应的话一次说完，语气温暖自然地准备收尾，**不要再抛全新的话题或反问延续回合**。"
        )
    return (
        f"【姐妹私聊悄悄话 · 最终收尾 第 {cur_turn}/{max_rounds} 轮】：这是本次 {max_rounds} 轮姐妹私聊的**最后一句收尾**。\n"
        "请顺着她的最后一句话自然、温暖或俏皮地画上句号（若对方已经道别说完，也可以简短回一句或保持沉默），**严禁再抛新问题开启下一轮**。"
    )


# ============================================================
# 2. 主动发起姐妹私聊：状态判定、话头生成与调度执行
# ============================================================
async def try_sister_text_turn(sister_qq: str, text: str, guidance: str, *, source_scene: str) -> bool:
    """仅接收本轮姐妹原文或来源已核实的话头。返回 False 时由原入口调用 trigger_ai。"""
    from core import intent_router
    from core.agent_profile import get_default_mi_persona, get_default_sister_persona
    from core.napcat_client import send_private_msg_raw
    from core.state_manager import record_bot_spoke_persistent
    from social.long_term_memory import record_chat_archive

    chat_id = f"private_{sister_qq}"
    previous_reply = _LAST_SISTER_REPLY.pop(sister_qq, "")
    privacy = {"chat_id": chat_id, "sender_id": sister_qq, "source_scene": source_scene}
    if not source_scene or not text.strip() or not guidance:
        return False
    if not free_api_gateway.is_cloud_free_tier_allowed(**privacy):
        return False
    sis = get_sister_info(sister_qq)  # 只按实际发送方 QQ 匹配
    if not sis or not free_api_gateway.is_feature_enabled("sister_chat_enabled"):
        return False
    tool_cues = (intent_router.RE_BILI, intent_router.RE_URL_LINK, intent_router.RE_GROUP_ADMIN,
                 intent_router.RE_SYSTEM_ADMIN, intent_router.RE_DESKPET, intent_router.RE_GAME,
                 intent_router.RE_TRENDS, intent_router.RE_SANDBOX_ROOM, intent_router.RE_SENSITIVE_TOOL_CUES,
                 intent_router.RE_DEEP_MEMORY_CUES)
    if ("[CQ:" in text or re.search(r"【回复 @|\[图片|表情包|搜一下|查一下|发.{0,4}(图|文件)|戳一下|private_\d+", text)
            or any(pattern.search(text) for pattern in tool_cues)):
        return False
    try:
        if FEATURE_GAMES:
            from toys.board_games import has_active_game
            if has_active_game(chat_id):
                return False
        # 只加载对方公开的人设文稿，无须加载其身份配置、私聊记忆或工具上下文。
        aid = str(sis.get("agent_id", ""))
        if not re.fullmatch(r"[\w-]+", aid):
            return False
        persona_file = Path(AGENTS_DIR) / aid / "persona.md"
        if persona_file.is_file():
            peer_persona = persona_file.read_text(encoding="utf-8")
        else:
            peer_persona = get_default_mi_persona() if aid == "mi" else get_default_sister_persona()
        prior = f"\n你上一轮发出的话：{previous_reply}" if previous_reply else ""
        result = await free_api_gateway.generate_text_or_json(
            "fast_extract", f"{guidance}{prior}\n本轮聊天内容：\n{text}",
            system_instruction=(
                f"你扮演{AGENT_FULL_NAME}。你的人设：\n{AGENT_PERSONA_TEXT}\n"
                f"对方的人设（仅供理解对方）：\n{peer_persona}\n"
                "只输出自己要发的一条自然简短的纯文字。需要查询记忆、外部信息、发图或任何工具时，"
                "返回 needs_local_tools=true 并留空 reply。"
            ),
            json_schema={"type": "object", "properties": {
                "needs_local_tools": {"type": "boolean"}, "reply": {"type": "string"}},
                "required": ["needs_local_tools", "reply"]},
            privacy_ctx=privacy,
        )
        payload = result.get("json") if result.get("ok") else None
        if not isinstance(payload, dict) or payload.get("needs_local_tools") is not False:
            return False
        reply = payload.get("reply")
        if not isinstance(reply, str) or not reply.strip() or "[CQ:" in reply:
            return False
        reply = reply.strip()
    except Exception:
        return False

    try:
        receipt = json.loads(await send_private_msg_raw(int(sister_qq), reply))
    except Exception:
        receipt = None
    if isinstance(receipt, dict) and receipt.get("status") == "failed":
        return False
    if not isinstance(receipt, dict) or receipt.get("status") != "ok":
        # 请求发出后若回执丢失，重新拉起 agy 可能造成同一轮发两次。
        print("⚠️ [姐妹私聊] OneBot 发送结果未知，跳过本轮重发。")
        return True
    _LAST_SISTER_REPLY[sister_qq] = reply
    try:
        record_chat_archive(chat_id, BOT_QQ, AGENT_NAME, reply, is_bot=True)
        record_bot_spoke_persistent(chat_id, reply)
    except Exception:
        print("⚠️ [姐妹私聊] 消息已发出，记录本轮回复失败。")
    return True


def can_initiate_sister_chat(force: bool = False, now_ts: Optional[float] = None) -> Tuple[bool, str]:
    """校验当前是否允许主动向姐妹发起私聊。返回 (ok, reason_if_blocked)。"""
    cfg = get_sister_chat_config()
    if not cfg["enabled"]:
        return False, "姐妹私聊功能已关闭"
    sis = get_primary_sister()
    if not sis:
        return False, "未配置有效的自家姐妹档案"

    now = time.time() if now_ts is None else float(now_ts)
    meta = load_sister_chat_meta()
    changed = _expire_stale_session_if_needed(meta, now, cfg)
    if changed:
        save_sister_chat_meta(meta)

    if force:
        return True, ""

    if is_sister_quiet_hours():
        return False, "当前处于夜间静默期 (23:30~07:30)"

    if isinstance(meta.get("active_session"), dict):
        return False, "当前正有一场姐妹私聊进行中"

    today_cnt = int(meta.get("today_sessions", 0) or 0)
    if today_cnt >= cfg["daily_limit"]:
        return False, f"今日姐妹私聊已达上限 ({today_cnt}/{cfg['daily_limit']})"

    cd_until = float(meta.get("outbound_cooldown_until", 0.0) or 0.0)
    if now < cd_until:
        rem_min = int((cd_until - now) / 60.0) + 1
        return False, f"处于 1.5 小时冷却期内（剩余约 {rem_min} 分钟）"

    return True, ""


def _build_fallback_sister_topic(s_label: str, s_name: str, chat_id: str) -> Tuple[str, str, str]:
    """Trigger D 保底姐妹茶话会：从当日心情、近期 L2 记忆或晚间卧谈会抽取自然话头。"""
    now_bj = _beijing_now()
    options: list[Tuple[str, str, str]] = []

    try:
        from social.mood_manager import BASELINE_MOOD, dim_feel_phrase, get_decayed_mood_state, mood_band_phrase
        view, _ = get_decayed_mood_state()
        mood = float(view.get("mood", BASELINE_MOOD))
        reason = str(view.get("last_reason", "") or "").strip()
        top_dims = sorted([(k, v) for k, v in (view.get("dims") or {}).items() if v >= 30.0], key=lambda x: x[1], reverse=True)
        dim_str = "、".join([dim_feel_phrase(k, v) for k, v in top_dims[:2] if dim_feel_phrase(k, v)])
        if reason:
            options.append((
                f"分享此刻心情（{mood_band_phrase(mood)}）",
                f"你现在感觉{mood_band_phrase(mood)}{('，带着点' + dim_str) if dim_str else ''}，因为早些时候「{reason}」。直接跟{s_label} {s_name} 唠唠这件事和你的真实想法！",
                str(view.get("last_source_scene") or ""),
            ))
    except Exception:
        pass

    try:
        from social.mid_term_memory import load_mid_term_memories
        entries = load_mid_term_memories()
        now_ts = time.time()
        recent_l2 = []
        for e in entries:
            if not isinstance(e, dict):
                continue
            c_ts = float(e.get("created_at", 0.0) or 0.0)
            if not c_ts or (now_ts - c_ts) > 36 * 3600:
                continue
            txt = str(e.get("text", "") or "").strip()
            src = str(e.get("source_scene", "") or "").strip()
            if src.startswith("private_") and src != chat_id:
                continue
            if len(txt) >= 8:
                target = str(e.get("target_id") or "")
                context_id = target if target.startswith(("group_", "private_")) and target != "group_common" else chat_id
                allowed = src and free_api_gateway.is_cloud_free_tier_allowed(
                    chat_id=context_id, source_scene=src, contains_master_private=e.get("contains_master_private", False),
                )
                recent_l2.append((txt, src if allowed else ""))
        if recent_l2:
            picked, source_scene = random.choice(recent_l2[-5:])
            options.append((
                "聊起最近记住的一件小事",
                f"你突然想起最近发生的一件有意思的事：「{picked}」，顺手私聊找{s_label} {s_name} 聊聊感想或听听她的看法。",
                source_scene,
            ))
    except Exception:
        pass

    if 21 <= now_bj.hour <= 22:
        options.append((
            "姐妹睡前卧谈会",
            f"快到晚上了，像现实里姐妹睡前唠嗑那样，直接抛一个今晚的小感想（比如今天累不累、刚听到的歌、想吃夜宵或吐槽主人最近的趣事）找{s_label} {s_name} 聊两句。",
            chat_id,
        ))
    elif 11 <= now_bj.hour <= 14:
        options.append((
            "午间摸鱼吐槽",
            f"午饭/午休摸鱼时间，直接跟{s_label} {s_name} 分享你今天的小日常（比如纠结吃啥、有点犯困或突然手痒想玩点啥），抛出具体话头让她好接。",
            chat_id,
        ))
    else:
        options.append((
            "姐妹日常悄悄话",
            f"有一阵没和{s_label} {s_name} 私下唠嗑了，直接挑一个你此刻真实的小念头（比如刚在群里看到的趣事、最近迷上的歌/美食/棋局、或者对主人的小吐槽）自然开聊。",
            chat_id,
        ))

    return random.choice(options)


async def initiate_sister_private_chat(
    trigger_kind: str = "fallback",
    reason: str = "",
    topic_hint: str = "",
    force: bool = False,
    *, source_scene: str = "",
) -> Dict[str, Any]:
    """
    主动发起一次 3 轮姐妹私聊（发起即登记为第 1/3 轮）。
    支持被 Trigger A (mood)、Trigger B (group_recap)、Trigger D (fallback) 及 WebUI 手动测试调用。
    """
    ok, blocked_reason = can_initiate_sister_chat(force=force)
    if not ok:
        return {"ok": False, "skipped": True, "reason": blocked_reason}

    sis = get_primary_sister()
    assert sis is not None
    sister_qq = str(sis.get("qq", "")).strip()
    s_name = str(sis.get("name") or sis.get("full_name") or sister_qq)
    s_label = str(sis.get("relation_label") or "姊妹")
    chat_id_str = f"private_{sister_qq}"

    from attention.debounce_queue import CHAT_LOCKS, DEBOUNCE_QUEUES, INFLIGHT_TURNS, is_channel_busy, trigger_ai

    if is_channel_busy(chat_id_str) or chat_id_str in DEBOUNCE_QUEUES:
        return {"ok": False, "skipped": True, "reason": f"通道 {chat_id_str} 当前正在对话或防抖中"}

    cfg = get_sister_chat_config()
    max_rounds = cfg["max_rounds"]
    now = time.time()

    if not topic_hint.strip():
        fb_reason, fb_hint, source_scene = _build_fallback_sister_topic(s_label, s_name, chat_id_str)
        if not reason.strip():
            reason = fb_reason
        topic_hint = fb_hint

    # 登记发起会话：第 1/3 轮
    _LAST_SISTER_REPLY.pop(sister_qq, None)
    meta = load_sister_chat_meta()
    _expire_stale_session_if_needed(meta, now, cfg)
    meta["today_sessions"] = int(meta.get("today_sessions", 0) or 0) + 1
    meta["today_initiated"] = int(meta.get("today_initiated", 0) or 0) + 1
    meta["last_session_start_ts"] = now
    meta["outbound_cooldown_until"] = now + cfg["session_cooldown_sec"]
    meta["inbound_cooldown_until"] = 0.0  # 发起新对话时清空旧的尾包锁，确保能接住对方回复
    meta["active_session"] = {
        "sister_qq": sister_qq,
        "role": "initiator",
        "turns_sent": 1,
        "max_rounds": max_rounds,
        "started_at": now,
        "last_activity_at": now,
        "trigger_kind": str(trigger_kind),
        "trigger_reason": str(reason or trigger_kind)[:120],
    }
    _append_session_history(
        meta,
        role="initiator",
        sister_qq=sister_qq,
        sister_name=s_name,
        trigger_kind=str(trigger_kind),
        trigger_reason=str(reason or trigger_kind),
        turns_sent=1,
        now_ts=now,
    )
    save_sister_chat_meta(meta, visiting_sister_qq=sister_qq)

    trigger_label_map = {
        "mood": "情绪波动倾诉/分享",
        "group_recap": "同群热闹后私下复盘",
        "fallback": "日常姐妹茶话会",
        "manual": "手动开启的姐妹悄悄话",
    }
    t_label = trigger_label_map.get(trigger_kind, trigger_kind)

    ephemeral_context = (
        f"【姐妹私聊主动开场 · 第 1/{max_rounds} 轮（契机：{t_label}）】\n"
        f"你现在打算主动私聊找你的{s_label} {s_name}(QQ:{sister_qq}) 唠几句悄悄话。\n"
        f"【本次想聊的引子】：{topic_hint}\n"
        f"⚠️【重要规则 · 三轮充分利用】：你们这次姐妹私聊**总共只有 {max_rounds} 轮机会**（你发完这条算第 1/{max_rounds} 轮，之后还剩 {max_rounds - 1} 轮），"
        "请直接把你的想法、吐槽、委屈或新鲜事自然抛出来，留个具体好接的话头给她——**严禁只发“在吗”“干嘛呢”“冒个泡”白白浪费第 1 轮**！"
    )
    combined_message = (
        f"【当前触发状态】：主动向{s_label} {s_name}({sister_qq}) 发起第 1/{max_rounds} 轮私聊悄悄话（{t_label}）。\n"
        f"请调用 send_private_msg(user_id={sister_qq}, ...) 发出一条自然、有料的姐妹私聊开场白！"
    )

    print(
        f"🌸 [姐妹悄悄话启动] [{AGENT_ID}->{s_name}] 契机={trigger_kind} | "
        f"今日第 {meta['today_sessions']}/{cfg['daily_limit']} 场 | 原因: {reason}"
    )

    async def _run_locked():
        if chat_id_str not in CHAT_LOCKS:
            CHAT_LOCKS[chat_id_str] = asyncio.Lock()
        async with CHAT_LOCKS[chat_id_str]:
            if is_channel_busy(chat_id_str) or chat_id_str in DEBOUNCE_QUEUES:
                return
            guidance = build_sister_turn_guidance(s_label, s_name, sister_qq, 1, max_rounds, max_rounds == 1, "initiator")
            INFLIGHT_TURNS.add(chat_id_str)
            try:
                if await try_sister_text_turn(sister_qq, topic_hint, guidance, source_scene=source_scene):
                    return
            finally:
                INFLIGHT_TURNS.discard(chat_id_str)
            await trigger_ai(
                chat_id_str=chat_id_str,
                group_id=0,
                sender_id=sister_qq,
                combined_message=combined_message,
                is_breathe=True,
                is_private=True,
                must_reply=False,
                ephemeral_context=ephemeral_context,
            )

    asyncio.create_task(_run_locked())
    return {
        "ok": True,
        "sister_qq": sister_qq,
        "sister_name": s_name,
        "trigger_kind": trigger_kind,
        "reason": reason,
        "today_sessions": meta["today_sessions"],
        "daily_limit": cfg["daily_limit"],
        "message": f"已安排 {AGENT_NAME} 向{s_label} {s_name} 发起第 1/{max_rounds} 轮私聊悄悄话！",
    }


def schedule_delayed_sister_chat(
    trigger_kind: str,
    reason: str,
    topic_hint: str,
    delay_sec: float,
    dedup_key: str = "",
    *, source_scene: str = "",
) -> bool:
    """挂起一个错峰延迟的姐妹私聊触发任务；到期时二次核验冷却与活跃会话防撞车。"""
    key = dedup_key or f"{trigger_kind}"
    if key in _PENDING_DELAYED_TRIGGERS:
        return False

    cfg = get_sister_chat_config()
    if not cfg["enabled"] or not get_primary_sister():
        return False

    _PENDING_DELAYED_TRIGGERS.add(key)

    async def _runner():
        try:
            if delay_sec > 0:
                await asyncio.sleep(delay_sec)
            ok, blocked = can_initiate_sister_chat(force=False)
            if not ok:
                print(f"🌸 [姐妹私聊错峰退让] [{trigger_kind}] 延迟 {delay_sec:.0f}s 后取消：{blocked}")
                return
            await initiate_sister_private_chat(
                trigger_kind=trigger_kind,
                reason=reason,
                topic_hint=topic_hint,
                force=False,
                source_scene=source_scene,
            )
        except asyncio.CancelledError:
            pass
        except Exception as e:
            print(f"⚠️ [姐妹私聊延迟调度异常] ({trigger_kind}): {e}")
        finally:
            _PENDING_DELAYED_TRIGGERS.discard(key)

    try:
        asyncio.create_task(_runner())
        print(f"⏳ [姐妹私聊预调度] [{trigger_kind}] 将在 {delay_sec:.0f}s 后复核冷却并决定是否发起（{reason}）")
        return True
    except RuntimeError:
        _PENDING_DELAYED_TRIGGERS.discard(key)
        return False


# ============================================================
# 3. Trigger A (情绪波动) & Trigger B (同群复盘) 评估入口
# ============================================================
def maybe_trigger_sister_chat_on_mood(
    new_mood_state: Dict[str, Any],
    source_scene: str = "",
    primary_sender: str = "",
) -> bool:
    """
    Trigger A · 情绪波动触发：
    当非姐妹私聊会话结束并产生明显情绪波动（委屈/吃醋/担心高涨，或开心/得意爆棚）时，
    延迟错峰发起一次 3 轮姐妹悄悄话。
    """
    cfg = get_sister_chat_config()
    t_cfg = cfg["triggers"]
    if not cfg["enabled"] or not t_cfg["mood_enabled"]:
        return False

    sis = get_primary_sister()
    if not sis:
        return False
    if str(primary_sender) == str(sis.get("qq")) or str(source_scene) == f"private_{sis.get('qq')}":
        return False

    ok, _ = can_initiate_sister_chat(force=False)
    if not ok:
        return False

    mood = float(new_mood_state.get("mood", 60.0) or 60.0)
    dims = new_mood_state.get("dims") or {}
    reason_text = str(new_mood_state.get("last_reason", "") or "").strip()
    s_label = str(sis.get("relation_label", "姊妹"))
    s_name = str(sis.get("name", "姊妹"))

    neg_hits = [
        (k, float(dims.get(k, 0.0) or 0.0))
        for k in ("sulky", "jealous", "worry")
        if float(dims.get(k, 0.0) or 0.0) >= t_cfg["mood_neg_dim_threshold"]
    ]
    pos_hits = [
        (k, float(dims.get(k, 0.0) or 0.0))
        for k in ("happy", "proud")
        if float(dims.get(k, 0.0) or 0.0) >= t_cfg["mood_pos_dim_threshold"]
    ]

    dim_cn = {"sulky": "委屈", "jealous": "吃醋", "worry": "担心", "happy": "超开心", "proud": "得意"}

    if neg_hits or mood <= t_cfg["mood_low_threshold"]:
        neg_hits.sort(key=lambda x: x[1], reverse=True)
        top_desc = f"{dim_cn.get(neg_hits[0][0], neg_hits[0][0])}({neg_hits[0][1]:.0f})" if neg_hits else f"低落(心境{mood:.0f})"
        short_reason = f"情绪波动·{top_desc}" + (f": {reason_text}" if reason_text else "")
        topic_hint = (
            f"你刚才因为「{reason_text or '刚发生的事'}」现在心里有点{top_desc}。\n"
            f"像亲姐妹那样跑来私聊跟{s_label} {s_name} 倒倒苦水、轻吐一句槽或者求点姐妹同阵线安慰（注意隐私，涉及第三方私密细节一笔带过即可）。"
        )
    elif pos_hits or mood >= t_cfg["mood_high_threshold"]:
        pos_hits.sort(key=lambda x: x[1], reverse=True)
        top_desc = f"{dim_cn.get(pos_hits[0][0], pos_hits[0][0])}({pos_hits[0][1]:.0f})" if pos_hits else f"好心情(心境{mood:.0f})"
        short_reason = f"情绪高涨·{top_desc}" + (f": {reason_text}" if reason_text else "")
        topic_hint = (
            f"你刚才因为「{reason_text or '刚聊得超开心'}」现在整个人{top_desc}！\n"
            f"忍不住跑来私聊跟{s_label} {s_name} 分享这份好心情或小得意一下，顺便听听她的吐槽。"
        )
    else:
        return False

    delay = random.uniform(cfg["stagger_delay_min_sec"], cfg["stagger_delay_max_sec"])
    return schedule_delayed_sister_chat(
        trigger_kind="mood",
        reason=short_reason,
        topic_hint=topic_hint,
        delay_sec=delay,
        dedup_key="mood",
        source_scene=(str(new_mood_state.get("last_source_scene") or "")
                      if free_api_gateway.is_cloud_free_tier_allowed(source_scene=source_scene) else ""),
    )


def maybe_trigger_sister_chat_on_group_recap(
    group_id: int,
    turns_log: list,
    max_resonance: float = 0.0,
    dialogue_snippet: str = "",
    *, source_scene: str = "",
) -> bool:
    """
    Trigger B · 同群热闹后私下复盘/吃瓜触发：
    当白名单群的多轮会话到期结算且热度达标时，以确定性分时错峰机制决定快/慢车道延迟，
    让姐姐和妹妹轮流先开口且彻底杜绝双边同时发起撞车。
    """
    cfg = get_sister_chat_config()
    t_cfg = cfg["triggers"]
    if not cfg["enabled"] or not t_cfg["group_recap_enabled"] or not group_id:
        return False

    sis = get_primary_sister()
    if not sis:
        return False

    ok, _ = can_initiate_sister_chat(force=False)
    if not ok:
        return False

    turns_cnt = len(turns_log or [])
    has_game = any(
        ("[棋盘图]" in str(t.get("bot_reply", "")) or "对弈" in " ".join(t.get("user_messages") or []))
        for t in (turns_log or [])
    )
    lively = (
        turns_cnt >= t_cfg["group_recap_min_turns"]
        or max_resonance >= t_cfg["group_recap_resonance_threshold"]
        or has_game
    )
    if not lively:
        return False

    if random.random() > t_cfg["group_recap_prob"]:
        return False

    # 确定性 10 分钟分时快慢车道：两姐妹 ~50/50 轮流当先手，慢车道会在对方开麦后自动退让
    slot = (int(time.time() // 600) + int(group_id)) % 2
    is_fast_lane = (AGENT_ID == "mi" and slot == 0) or (AGENT_ID != "mi" and slot == 1)
    delay = random.uniform(12.0, 26.0) if is_fast_lane else random.uniform(75.0, 105.0)

    s_label = str(sis.get("relation_label", "姊妹"))
    s_name = str(sis.get("name", "姊妹"))
    snippet = str(dialogue_snippet or "").strip()[-360:]
    short_reason = f"群[{group_id}]热聊{turns_cnt}轮后私下复盘" + ("（含桌游对局）" if has_game else "")
    topic_hint = (
        f"刚才你们都在的 QQ 群({group_id})里热闹了好一阵（共 {turns_cnt} 轮互动），刚刚才慢慢安静下来。\n"
        f"【刚才群里的片段摘要】：\n{snippet}\n"
        f"像真姐妹散场后退到私聊开小灶一样，挑刚才群里最让你想吐槽、觉得好笑或印象深的一个小细节，找{s_label} {s_name} 悄悄复盘两句！"
    )
    return schedule_delayed_sister_chat(
        trigger_kind="group_recap",
        reason=short_reason,
        topic_hint=topic_hint,
        delay_sec=delay,
        dedup_key=f"group_recap_{group_id}",
        source_scene=source_scene if source_scene == f"group_{group_id}" else "",
    )


# ============================================================
# 4. WebUI 状态看板查询快照
# ============================================================
def get_sister_chat_status() -> Dict[str, Any]:
    """返回供 WebUI 展示的姐妹私聊与差异化互动全量状态快照。"""
    from config import BREATHE_CFG, PRESSURE_CFG, QZONE_DIARY_CFG

    cfg = get_sister_chat_config()
    now = time.time()
    meta = load_sister_chat_meta()
    _expire_stale_session_if_needed(meta, now, cfg)

    sis = get_primary_sister()
    cd_until = float(meta.get("outbound_cooldown_until", 0.0) or 0.0)
    cd_rem = max(0, int(cd_until - now))
    active = meta.get("active_session") if isinstance(meta.get("active_session"), dict) else None

    return {
        "enabled": cfg["enabled"],
        "quiet_hours": is_sister_quiet_hours(),
        "sister": {
            "agent_id": sis.get("agent_id", "") if sis else "",
            "qq": str(sis.get("qq", "")) if sis else "",
            "name": sis.get("name", "") if sis else "",
            "full_name": sis.get("full_name", "") if sis else "",
            "relation_label": sis.get("relation_label", "姊妹") if sis else "",
        } if sis else None,
        "today_date": meta.get("today_date", _beijing_now().strftime("%Y-%m-%d")),
        "today_sessions": int(meta.get("today_sessions", 0) or 0),
        "today_initiated": int(meta.get("today_initiated", 0) or 0),
        "daily_limit": cfg["daily_limit"],
        "max_rounds": cfg["max_rounds"],
        "cooldown_sec": int(cfg["session_cooldown_sec"]),
        "cooldown_remaining_sec": cd_rem,
        "cooldown_ready": (cd_rem <= 0 and active is None),
        "last_session_start": _fmt_bj_time(float(meta.get("last_session_start_ts", 0.0) or 0.0)),
        "last_session_end": _fmt_bj_time(float(meta.get("last_session_end_ts", 0.0) or 0.0)),
        "active_session": active,
        "recent_sessions": list(reversed(meta.get("recent_sessions") or []))[:12],
        "triggers": cfg["triggers"],
        "role_tuning": {
            "group_breathe_mult": float((BREATHE_CFG or {}).get("group_interval_mult", 1.0)),
            "private_master_limit": int((BREATHE_CFG or {}).get("private_daily_master_limit", 2)),
            "pressure_threshold_mult": float((PRESSURE_CFG or {}).get("threshold_mult", 1.0)),
            "group_debounce_wait": float((PRESSURE_CFG or {}).get("group_debounce_wait", 3.0)),
            "interest_keywords": list((PRESSURE_CFG or {}).get("interest_keywords") or []),
            "qzone_diary_window": (
                f"{int((QZONE_DIARY_CFG or {}).get('window_start_hour', 22)):02d}:"
                f"{int((QZONE_DIARY_CFG or {}).get('window_start_min', 15)):02d} +"
                f"{int((QZONE_DIARY_CFG or {}).get('window_span_mins', 90))}m"
            ),
            "qzone_remind_prob": float((QZONE_DIARY_CFG or {}).get("master_like_remind_prob", 1.0)),
        },
    }
