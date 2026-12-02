"""
config.py — 多 Agent Profile 驱动的全局配置中心 (B1 单代码库架构)

通过环境变量 QQ_AGENT_ID（或 bot_daemon --agent <id>）动态加载 agents/<id>/profile.json 与 persona.md，
确保主守护进程、MCP 子进程 (qq_mcp_server / bili_mcp_server) 与 WebUI 工作进程数据严格隔离。
"""
import os
import uuid
import json
import sys
import re
import datetime

from core.agent_profile import (
    BASE_DIR,
    AGENTS_DIR,
    DEFAULT_AGENT_ID,
    resolve_agent_id,
    load_agent_profile,
    list_available_agents,
)

# ============================================================
# 1. 加载当前活跃 Agent Profile 与独立数据/日志目录
# ============================================================
AGENT_ID = resolve_agent_id()
ACTIVE_PROFILE = load_agent_profile(AGENT_ID)

DATA_DIR = ACTIVE_PROFILE["paths"]["data_dir"]
LOGS_DIR = ACTIVE_PROFILE["paths"]["logs_dir"]

# 全局共享的外部只读缓存与曲库（跨 Agent 复用）
SHARED_TRENDS_FILE = os.path.join(BASE_DIR, "today_hot_trends.json")
SHARED_MUSIC_DIR = os.path.join(BASE_DIR, "music")

# 按 Agent 独立隔离的状态与记忆路径
ALLOWED_GROUPS_FILE = os.path.join(DATA_DIR, "allowed_groups.json")
BOT_WHITELIST_FILE = os.path.join(DATA_DIR, "bot_whitelist.json")
PROFILES_FILE = os.path.join(DATA_DIR, "user_profiles.json")
IMAGE_VAULT_FILE = os.path.join(DATA_DIR, "image_vault.json")
MEMES_FILE = os.path.join(DATA_DIR, "memes.json")
IMAGE_CACHE_DIR = os.path.join(DATA_DIR, "image_cache")
MEMES_DIR = os.path.join(DATA_DIR, "memes")
QZONE_HISTORY_FILE = os.path.join(DATA_DIR, "qzone_history.json")
SEEN_FRIEND_FEEDS_FILE = os.path.join(DATA_DIR, "seen_friend_feeds.json")
QZONE_SPECIAL_CARE_FILE = os.path.join(DATA_DIR, "qzone_special_care.json")
QZONE_OBSERVER_STATE_FILE = os.path.join(DATA_DIR, "qzone_observer_state.json")
CHAT_STATE_FILE = os.path.join(DATA_DIR, "chat_state.json")
MCP_LOG_FILE = os.path.join(DATA_DIR, "mcp_activity.log")
DESKPET_LOG_FILE = os.path.join(LOGS_DIR, "deskpet.log")
DESKPET_LINE_RE = re.compile(r'(DeskPet|desktop_master|桌宠|>> pet_|\[deskpet)')
MUTED_USERS_FILE = os.path.join(DATA_DIR, "muted_users.json")

# B站智能体相关配置路径
BILI_CREDENTIAL_FILE = os.path.join(DATA_DIR, "bili_credential.json")
BILI_CACHE_FILE = os.path.join(DATA_DIR, "today_bili_feed.json")
BILI_SEEN_FILE = os.path.join(DATA_DIR, "seen_bili_videos.json")
BILI_NOTES_DIR = os.path.join(DATA_DIR, "bili_notes")
BILI_INBOX_STATE_FILE = os.path.join(DATA_DIR, "bili_inbox_state.json")
BILI_DYNAMIC_HISTORY_FILE = os.path.join(DATA_DIR, "bili_dynamic_history.json")
BILI_COMMENT_HISTORY_FILE = os.path.join(DATA_DIR, "bili_comment_history.json")

# 情绪状态机与三层记忆系统配置路径
MOOD_STATE_FILE = os.path.join(DATA_DIR, "mood_state.json")
LIBIDO_STATE_FILE = os.path.join(DATA_DIR, "libido_state.json")
PLASTICITY_STATE_FILE = os.path.join(DATA_DIR, "plasticity_state.json")
SANDBOX_DIR = os.path.join(DATA_DIR, "sandbox")
SANDBOX_WORKSPACE_DIR = os.path.join(SANDBOX_DIR, "workspace")
SANDBOX_ROOM_STATE_FILE = os.path.join(SANDBOX_DIR, "room_state.json")
SANDBOX_STUDIO_INDEX_FILE = os.path.join(SANDBOX_DIR, "studio_index.json")
SANDBOX_PUBLIC_BUNDLE_DIR = os.path.join(SANDBOX_DIR, "public_bundle")
SANDBOX_PUBLIC_STATE_FILE = os.path.join(SANDBOX_DIR, "public_showcase_state.json")
MID_TERM_MEMORY_FILE = os.path.join(DATA_DIR, "mid_term_memory.json")
LONG_TERM_DB_FILE = os.path.join(DATA_DIR, "long_term_memory.db")
MEMORY_ARCHIVE_DIR = os.path.join(DATA_DIR, "memory_archive")

# 娱乐玩具与互动小游戏配置路径
OMIKUJI_DAILY_FILE = os.path.join(DATA_DIR, "omikuji_daily.json")
BOARD_GAMES_STATE_FILE = os.path.join(DATA_DIR, "board_games_state.json")
GAME_RENDERS_DIR = os.path.join(IMAGE_CACHE_DIR, "games")

# 桌宠配置路径
DESKPET_CACHE_DIR = os.path.join(IMAGE_CACHE_DIR, "deskpet")
DESKPET_STATE_FILE = os.path.join(DATA_DIR, "deskpet_state.json")

# ============================================================
# 2. 功能开关 (Features)
# ============================================================
AGENT_FEATURES = dict(ACTIVE_PROFILE.get("features") or {})
FEATURE_BILI = bool(AGENT_FEATURES.get("bili", False))
FEATURE_TTS = bool(AGENT_FEATURES.get("tts", False))
FEATURE_DESKPET = bool(AGENT_FEATURES.get("deskpet", False))
FEATURE_QZONE = bool(AGENT_FEATURES.get("qzone", True))
FEATURE_LIBIDO = bool(AGENT_FEATURES.get("libido", True))
FEATURE_PLASTICITY = bool(AGENT_FEATURES.get("plasticity", False))
PLASTICITY_CFG = dict(ACTIVE_PROFILE.get("plasticity") or {})
FEATURE_SANDBOX = bool(AGENT_FEATURES.get("sandbox", False))
SANDBOX_CFG = dict(ACTIVE_PROFILE.get("sandbox") or {})
FEATURE_GAMES = bool(AGENT_FEATURES.get("games", True))
FEATURE_OMIKUJI = bool(AGENT_FEATURES.get("omikuji", True))
FEATURE_TRENDS = bool(AGENT_FEATURES.get("trends", True))
FEATURE_BREATHE = bool(AGENT_FEATURES.get("breathe", True))
FEATURE_FRIEND_REQUEST = bool(AGENT_FEATURES.get("friend_request", True))
FEATURE_DAILY_MEMORY = bool(AGENT_FEATURES.get("daily_memory", True))

def ensure_agent_runtime_dirs() -> None:
    """为使用本地存储的服务准备当前角色的目录。配置与只读查询可以独立加载。"""
    paths = [DATA_DIR, LOGS_DIR, IMAGE_CACHE_DIR, GAME_RENDERS_DIR, MEMES_DIR, MEMORY_ARCHIVE_DIR]
    if FEATURE_BILI:
        paths.append(BILI_NOTES_DIR)
    if FEATURE_DESKPET:
        paths.append(DESKPET_CACHE_DIR)
    for path in paths:
        os.makedirs(path, exist_ok=True)

# ============================================================
# 3. 身份、人设与认证常量
# ============================================================
AGENT_NAME = str(ACTIVE_PROFILE.get("name") or AGENT_ID).strip()
AGENT_FULL_NAME = str(ACTIVE_PROFILE.get("full_name") or AGENT_NAME).strip()
AGENT_DISPLAY_NAME = str(ACTIVE_PROFILE.get("display_name") or f"{AGENT_FULL_NAME} ({AGENT_NAME})").strip()
AGENT_ENGLISH_TAG = str(ACTIVE_PROFILE.get("english_tag") or AGENT_ID).strip()
AGENT_WAKE_WORDS = [str(w).strip() for w in (ACTIVE_PROFILE.get("wake_words") or [AGENT_NAME, AGENT_FULL_NAME]) if str(w).strip()]
AGENT_CARD_AWAKE = str(ACTIVE_PROFILE.get("card_awake") or AGENT_FULL_NAME).strip()
AGENT_CARD_SLEEP = str(ACTIVE_PROFILE.get("card_sleep") or f"{AGENT_FULL_NAME}(。-ω-)zzz").strip()
AGENT_CONTINUATION_ANCHOR = str(ACTIVE_PROFILE.get("continuation_anchor") or "").strip()
AGENT_POKE_BODY_HINT = str(ACTIVE_PROFILE.get("poke_body_hint") or "脸颊/肩膀").strip()
AGENT_POKE_REACTION_HINT = str(ACTIVE_PROFILE.get("poke_reaction_hint") or "自然俏皮反应").strip()
AGENT_PERSONA_TEXT = str(ACTIVE_PROFILE.get("persona_text") or "").strip()
AGENT_OMIKUJI_CFG = dict(ACTIVE_PROFILE.get("omikuji") or {})
BOT_ARCHIVE_SPEAKER = f"{AGENT_NAME}(你)"

BOT_QQ = str(ACTIVE_PROFILE.get("bot_qq") or "").strip()
MASTER_QQ = str(ACTIVE_PROFILE.get("master_qq") or os.environ.get("MASTER_QQ") or "YOUR_MASTER_QQ").strip()
_onebot_cfg = dict(ACTIVE_PROFILE.get("onebot") or {})
NAPCAT_TOKEN = str(_onebot_cfg.get("token") or "").strip()
BOT_NAMESPACE = uuid.UUID(str(ACTIVE_PROFILE.get("bot_namespace") or "f5a8b792-c12e-4b3f-9a1d-8e7c6d5b4a3f"))

# ============================================================
# 4. 端口与通信 URL
# ============================================================
ONEBOT_HTTP_URL = str(_onebot_cfg.get("http_url") or os.environ.get("ONEBOT_HTTP_URL") or "http://YOUR_ONEBOT_SERVER_IP:8300").strip().rstrip("/")
ONEBOT_WS_URL = str(_onebot_cfg.get("ws_url") or "").strip()

_ports_cfg = dict(ACTIVE_PROFILE.get("ports") or {})
INTERNAL_BUBBLE_PORT = int(_ports_cfg.get("internal_bubble_port", 18302))
INTERNAL_BUBBLE_URL = f"http://127.0.0.1:{INTERNAL_BUBBLE_PORT}/enqueue_bubbles"

TTS_PC_TAILSCALE_IP = str(_ports_cfg.get("tts_pc_tailscale_ip") or os.environ.get("TTS_PC_TAILSCALE_IP") or "YOUR_TTS_SERVER_IP").strip()
TTS_API_PORT = int(_ports_cfg.get("tts_api_port", 9880))
TTS_API_CANDIDATES = (
    f"http://{TTS_PC_TAILSCALE_IP}:{TTS_API_PORT}",
    f"http://127.0.0.1:{TTS_API_PORT}",
)

DESKPET_PC_TAILSCALE_IP = str(_ports_cfg.get("deskpet_pc_tailscale_ip") or os.environ.get("DESKPET_PC_TAILSCALE_IP") or "YOUR_DESKPET_SERVER_IP").strip()
DESKPET_API_PORT = int(_ports_cfg.get("deskpet_api_port", 7797))
DESKPET_API_CANDIDATES = (
    f"http://127.0.0.1:{DESKPET_API_PORT}",
    f"http://{DESKPET_PC_TAILSCALE_IP}:{DESKPET_API_PORT}",
)

# agy 可执行文件路径（优先当前用户路径，自动兼容系统路径）
AGY_EXECUTABLE = os.environ.get("AGY_EXECUTABLE", os.path.expanduser("~/.local/bin/agy"))
if not os.path.exists(AGY_EXECUTABLE):
    _cand = os.path.expanduser("~/.local/bin/agy")
    AGY_EXECUTABLE = _cand if os.path.exists(_cand) else ("/usr/local/bin/agy" if os.path.exists("/usr/local/bin/agy") else "agy")

_model_cfg = dict(ACTIVE_PROFILE.get("model") or {})
AGY_MODEL_FAMILY = str(_model_cfg.get("family") or "gemini-4-hydrogen").strip()
DEFAULT_AGY_MODEL = str(_model_cfg.get("default_model") or f"{AGY_MODEL_FAMILY}-high").strip()

# ============================================================
# 4.1. 各通道分级思考深度与跨进程并发上限
# ============================================================
CHAT_AGY_EFFORT = str(_model_cfg.get("chat_effort") or "medium").strip().lower()
BILI_AGY_EFFORT = str(_model_cfg.get("bili_effort") or "medium").strip().lower()
ROUTER_AGY_EFFORT = str(_model_cfg.get("router_effort") or "low").strip().lower()
OBSERVER_AGY_EFFORT = str(_model_cfg.get("observer_effort") or "medium").strip().lower()
BACKGROUND_AGY_EFFORT = str(_model_cfg.get("background_effort") or "low").strip().lower()

MAX_CONCURRENT_AGY = max(1, int(_model_cfg.get("max_concurrent_agy", 4)))
GLOBAL_AGY_SLOT_LIMIT = max(1, int(_model_cfg.get("global_agy_slot_limit", 6)))

DEFAULT_AGY_EFFORT = CHAT_AGY_EFFORT
ALLOWED_AGY_EFFORTS = ("low", "medium", "high")


def normalize_agy_effort(effort: str | None = None, allow_low: bool = True) -> str:
    """规范化思考深度：仅允许 low/medium/high，严禁使用 xhigh/Extra"""
    eff = str(effort or DEFAULT_AGY_EFFORT).strip().lower()
    if eff not in ALLOWED_AGY_EFFORTS:
        eff = "high"
    if not allow_low and eff == "low":
        eff = "medium"
    return eff


def build_agy_model_flags(
    effort: str | None = None,
    model: str | None = None,
    drop_effort: bool = False,
    allow_low: bool = True
) -> tuple[list[str], str, str]:
    """
    统一构造 agy CLI 的 --model 与 --effort 参数：
    - 若目标模型属于 gemini-4-hydrogen 系列（或已带 -low/-medium/-high 后缀），
      直接映射为 gemini-4-hydrogen-{low|medium|high} 且不重复传 --effort，防止 CLI 报无效参数；
    - 否则按标准 --model + --effort 拼接。
    返回: (cli_flags, resolved_model, resolved_effort)
    """
    eff = normalize_agy_effort(effort, allow_low=allow_low)
    base_model = str(model or DEFAULT_AGY_MODEL).strip()
    if not base_model:
        return ([f"--effort={eff}"] if not drop_effort else []), "", eff

    if base_model.startswith("gemini-4-hydrogen"):
        resolved_model = f"gemini-4-hydrogen-{eff}"
        return [f"--model={resolved_model}"], resolved_model, eff

    flags = [f"--model={base_model}"]
    if not drop_effort and not any(base_model.endswith(s) for s in ("-low", "-medium", "-high", "-xhigh")):
        flags.append(f"--effort={eff}")
    return flags, base_model, eff


# ============================================================
# 5. 网络代理隔离 (铁律 2)
# ============================================================
def sanitize_process_env():
    """清空当前 Python 主进程的代理环境变量，防止 WS/HTTP 本地连接被 Clash 拦截"""
    for key in ["HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"]:
        os.environ.pop(key, None)
    os.environ["NO_PROXY"] = "*"
    os.environ["no_proxy"] = "*"


def get_agy_env() -> dict:
    """生成传递给 agy 子进程的独立环境变量 (透传 QQ_AGENT_ID 并为大模型开启代理)"""
    sub_env = os.environ.copy()
    sub_env["QQ_AGENT_ID"] = AGENT_ID
    sub_env["HTTP_PROXY"] = "http://127.0.0.1:7890"
    sub_env["HTTPS_PROXY"] = "http://127.0.0.1:7890"
    # 让 agy 对本地及已配置的 OneBot HTTP/WS、TTS、桌宠与展馆主机直连，可用 QQAGENT_NO_PROXY 追加网段
    from urllib.parse import urlparse
    _np_hosts = ["127.0.0.1", "localhost"]
    for _cand in (urlparse(ONEBOT_HTTP_URL).hostname, urlparse(ONEBOT_WS_URL).hostname, TTS_PC_TAILSCALE_IP, DESKPET_PC_TAILSCALE_IP, str(SANDBOX_CFG.get("public_showcase_remote_host") or "").strip()):
        if _cand and not _cand.upper().startswith("YOUR_") and _cand not in _np_hosts:
            _np_hosts.append(_cand)
    for _extra in str(os.environ.get("QQAGENT_NO_PROXY", "")).split(","):
        _extra = _extra.strip()
        if _extra and _extra not in _np_hosts:
            _np_hosts.append(_extra)
    no_proxy = ",".join(_np_hosts)
    sub_env["NO_PROXY"] = no_proxy
    sub_env["no_proxy"] = no_proxy
    if "HOME" not in sub_env:
        sub_env["HOME"] = os.path.expanduser("~")
    return sub_env


# ============================================================
# 6. 姊妹识别、唤名匹配、差异化调度参数与数据迁移核查
# ============================================================
SISTER_AGENTS = list(ACTIVE_PROFILE.get("sisters") or [])
SISTER_INTERACTION_CFG = dict(ACTIVE_PROFILE.get("sister_interaction") or {})
GROUP_POKE_LIMIT_CFG = dict(ACTIVE_PROFILE.get("group_poke_limit") or {})
BREATHE_CFG = dict(ACTIVE_PROFILE.get("breathe") or {})
PRESSURE_CFG = dict(ACTIVE_PROFILE.get("pressure") or {})
QZONE_DIARY_CFG = dict(ACTIVE_PROFILE.get("qzone_diary") or {})
SISTER_PRIVATE_CHAT_CFG = dict(ACTIVE_PROFILE.get("sister_private_chat") or {})


def get_sister_info(sender_id: str = "", nickname: str = "") -> dict | None:
    """判断指定发送者是否属于当前 Agent 配置的自家姊妹。"""
    uid = str(sender_id or "").strip()
    nick = str(nickname or "").strip()
    if not SISTER_AGENTS:
        return None
    # 1. 优先按有效 QQ 精确匹配（忽略空串与占位符 0000000000）
    if uid and uid not in ("0", "0000000000"):
        for s in SISTER_AGENTS:
            sqq = str(s.get("qq", "")).strip()
            if sqq and sqq not in ("0", "0000000000") and uid == sqq:
                return s
    # 2. 次选按昵称精确匹配姊妹名称/全名（当 QQ 尚未回填时）
    if nick:
        nick_low = nick.lower()
        for s in SISTER_AGENTS:
            candidates = [str(s.get("name", "")).strip(), str(s.get("full_name", "")).strip()]
            for c in candidates:
                if c and nick_low == c.lower():
                    return s
    return None


def is_sister_agent(sender_id: str = "", nickname: str = "") -> bool:
    return get_sister_info(sender_id, nickname) is not None


def get_other_sister_wake_words() -> list[str]:
    """收集其他姊妹的独占唤名词（排除与当前 Agent 重叠的词）。"""
    own_low = {w.lower() for w in AGENT_WAKE_WORDS if w}
    words = []
    seen = set()
    for s in SISTER_AGENTS:
        pool = list(s.get("wake_words") or [])
        pool.extend([s.get("name", ""), s.get("full_name", "")])
        for w in pool:
            ws = str(w or "").strip()
            if ws and ws.lower() not in own_low and ws.lower() not in seen:
                seen.add(ws.lower())
                words.append(ws)
    return words


def is_calling_this_agent(raw_message: str) -> bool:
    """判断消息文本是否直接呼唤了当前 Agent 的名字或别名。"""
    msg = str(raw_message or "")
    if not msg:
        return False
    return any(w in msg for w in AGENT_WAKE_WORDS if w)


def is_calling_other_sister(raw_message: str) -> bool:
    """判断消息是否显式 @ 了其他姊妹 QQ 或呼唤了其他姊妹专属名字。"""
    msg = str(raw_message or "")
    if not msg:
        return False
    for s in SISTER_AGENTS:
        sqq = str(s.get("qq", "")).strip()
        if sqq and sqq not in ("0", "0000000000") and f"[CQ:at,qq={sqq}]" in msg:
            return True
    return any(w in msg for w in get_other_sister_wake_words())


def strip_agent_wake_prefix(text: str) -> str:
    """剥离消息开头对当前 Agent 的 @ 或唤名前缀。"""
    cleaned = str(text or "").strip()
    if not cleaned:
        return ""
    words = sorted({w for w in AGENT_WAKE_WORDS if w}, key=len, reverse=True)
    if words:
        words_pat = "|".join(re.escape(w) for w in words)
        pattern = rf"^(?:@?(?:{words_pat})|@\S+)[\s,，:：!！~～]*"
    else:
        pattern = r"^@\S+[\s,，:：!！~～]*"
    return re.sub(pattern, "", cleaned).strip()


def check_unmigrated_legacy_data() -> list[str]:
    """检测默认 Agent(mi) 根目录是否仍存在未迁移至 agents/mi/data 的核心旧数据。"""
    if AGENT_ID != DEFAULT_AGENT_ID or os.path.abspath(DATA_DIR) == os.path.abspath(BASE_DIR):
        return []
    key_files = ("long_term_memory.db", "user_profiles.json", "mood_state.json", "chat_state.json")
    pending = []
    for fname in key_files:
        src = os.path.join(BASE_DIR, fname)
        dst = os.path.join(DATA_DIR, fname)
        if os.path.exists(src) and os.path.getsize(src) > 0 and not os.path.exists(dst):
            pending.append(fname)
    return pending


# ============================================================
# 7. 白名单读取辅助
# ============================================================
def get_allowed_groups() -> set:
    """从 allowed_groups.json 热读取当前活跃白名单群"""
    try:
        if os.path.exists(ALLOWED_GROUPS_FILE):
            with open(ALLOWED_GROUPS_FILE, "r", encoding="utf-8") as f:
                return set(json.load(f))
    except Exception:
        pass
    return set()


def get_bot_whitelist_dict() -> dict:
    """
    从 bot_whitelist.json 热读取群 Bot 免压白名单字典。
    返回格式: {key_str: {"qq": str, "name": str, "added_at": str}}
    """
    try:
        if os.path.exists(BOT_WHITELIST_FILE):
            with open(BOT_WHITELIST_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                return raw
            if isinstance(raw, list):
                return {str(item).strip(): {"qq": str(item).strip(), "name": ""} for item in raw if str(item).strip()}
    except Exception:
        pass
    return {}


def get_bot_whitelist() -> set:
    """获取所有已登记在群 Bot 免压白名单中的 QQ 号集合"""
    data = get_bot_whitelist_dict()
    qqs = set()
    for k, v in data.items():
        if isinstance(v, dict) and v.get("qq"):
            qqs.add(str(v["qq"]).strip())
        elif str(k).isdigit():
            qqs.add(str(k).strip())
    return qqs


def is_bot_whitelisted(sender_id: str, nickname: str = "") -> bool:
    """
    判断指定群发言者是否属于主人指出的群 Bot 白名单（免计入群聊压力）。
    支持按 QQ 号精确匹配，或按预登记的 Bot 昵称匹配（首次命中昵称时自动回填绑定 QQ 号）。
    """
    uid_str = str(sender_id or "").strip()
    nick_str = str(nickname or "").strip()
    if not uid_str and not nick_str:
        return False

    data = get_bot_whitelist_dict()
    if not data:
        return False

    if uid_str and uid_str in data:
        return True

    for k, info in list(data.items()):
        if isinstance(info, dict):
            entry_qq = str(info.get("qq", "")).strip()
            entry_name = str(info.get("name", "")).strip()
            if uid_str and entry_qq and uid_str == entry_qq:
                return True
            if nick_str and entry_name and nick_str.lower() == entry_name.lower():
                if uid_str and not entry_qq:
                    try:
                        data.pop(k, None)
                        info["qq"] = uid_str
                        data[uid_str] = info
                        with open(BOT_WHITELIST_FILE, "w", encoding="utf-8") as f:
                            json.dump(data, f, indent=2, ensure_ascii=False)
                    except Exception:
                        pass
                return True
    return False


# ============================================================
# 8. MCP 工具审计日志与脑区/Transcript 路径兼容
# ============================================================
def _get_candidate_brain_roots() -> list:
    """收集宿主机上所有可能由 agy CLI 或 IDE 创建的 brain 目录路径（全用户兼容）"""
    base_homes = []
    for env_k in ("HOME", "USERPROFILE"):
        v = os.environ.get(env_k)
        if v and v not in base_homes:
            base_homes.append(v)
    cur_expand = os.path.expanduser("~")
    if cur_expand and cur_expand not in base_homes:
        base_homes.append(cur_expand)
    for fixed in ("/home/your_user", "/root"):
        if fixed not in base_homes:
            base_homes.append(fixed)

    candidates = []
    for h in base_homes:
        for app in ("antigravity-cli", "antigravity", "antigravity-ide"):
            candidates.append(os.path.join(h, ".gemini", app, "brain"))
    return candidates


def get_brain_dir() -> str:
    """返回当前环境下的 Antigravity brain 根目录，自动兼容 Linux CLI 与 IDE（全用户候选探测）"""
    cand = _get_candidate_brain_roots()
    for c in cand:
        if os.path.isdir(c):
            return c
    return cand[0]


def get_transcript_path(dynamic_conv_id: str) -> str:
    """返回指定会话的 transcript.jsonl 路径，优先在所有潜在用户目录中探测已存在的文件"""
    cid_str = str(dynamic_conv_id)
    cand_roots = _get_candidate_brain_roots()
    for root in cand_roots:
        p = os.path.join(root, cid_str, ".system_generated", "logs", "transcript.jsonl")
        if os.path.exists(p):
            return p
    primary_brain = get_brain_dir()
    return os.path.join(primary_brain, cid_str, ".system_generated", "logs", "transcript.jsonl")


def get_full_transcript_path(dynamic_conv_id: str) -> str:
    """返回指定会话的 transcript_full.jsonl 路径"""
    t_path = get_transcript_path(dynamic_conv_id)
    full_path = t_path.replace("transcript.jsonl", "transcript_full.jsonl")
    if os.path.exists(full_path):
        return full_path
    return t_path


def is_mcp_stdio_mode() -> bool:
    """检查当前是否运行在 stdio MCP 服务模式，严禁向 stdout 写入非 JSON-RPC 文本。"""
    return os.environ.get("QQ_MCP_STDIO_MODE", "").strip() == "1"


def is_deskpet_log_line(text: str) -> bool:
    """判断日志行是否属于 DeskPet 桌宠专属通道"""
    return bool(DESKPET_LINE_RE.search(str(text or "")))


def deskpet_log(*args, sep: str = " ") -> None:
    """桌宠专属日志：仅落盘 logs/deskpet.log（5MB 轮转为 .old），不进入滚动控制台与 all.log"""
    text = sep.join(str(a) for a in args).rstrip("\n")
    if not text.strip():
        return
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        os.makedirs(os.path.dirname(DESKPET_LOG_FILE), exist_ok=True)
        if os.path.exists(DESKPET_LOG_FILE) and os.path.getsize(DESKPET_LOG_FILE) > 5 * 1024 * 1024:
            bak = DESKPET_LOG_FILE + ".old"
            try:
                if os.path.exists(bak):
                    os.remove(bak)
                os.rename(DESKPET_LOG_FILE, bak)
            except Exception:
                pass
        with open(DESKPET_LOG_FILE, "a", encoding="utf-8") as f:
            for ln in text.split("\n"):
                if ln.strip():
                    f.write(f"[{now}] {ln.rstrip()}\n")
    except Exception:
        pass


def safe_log(*args, **kwargs):
    """stdio MCP 模式下将诊断日志自动路由至 stderr，避免污染 MCP JSON-RPC 管道；DeskPet 日志单独分流至 logs/deskpet.log。"""
    sep = kwargs.get("sep", " ")
    text = sep.join(str(a) for a in args)
    if "file" not in kwargs and is_deskpet_log_line(text):
        deskpet_log(text)
        return
    if "file" not in kwargs and is_mcp_stdio_mode():
        kwargs["file"] = sys.stderr
    print(*args, **kwargs)


def log_mcp_tool(tool_name: str, detail: str):
    """格式化打印并落盘 MCP 工具调用，按当前 Agent 独立写入各自数据与日志目录"""
    now_str = datetime.datetime.now().strftime("%H:%M:%S")
    full_now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log_line = f"🔧 [{now_str}] [{AGENT_ID}][MCP工具响应] >> {tool_name}: {detail}"
    if tool_name.startswith("pet_") or os.environ.get("QQ_LOCKED_TARGET_TYPE", "").strip() == "deskpet":
        deskpet_log(log_line)
        return
    try:
        sys.stderr.write(f"\n{log_line}\n")
        sys.stderr.flush()
    except Exception:
        pass
    try:
        os.makedirs(os.path.dirname(MCP_LOG_FILE), exist_ok=True)
        with open(MCP_LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"{log_line}\n")
    except Exception:
        pass
    try:
        os.makedirs(LOGS_DIR, exist_ok=True)
        tool_log_file = os.path.join(LOGS_DIR, "tool.log")
        with open(tool_log_file, "a", encoding="utf-8") as f:
            f.write(f"[{full_now}] {log_line}\n")
    except Exception:
        pass
